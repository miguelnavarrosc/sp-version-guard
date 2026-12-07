import datetime
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Dict, List, Optional, Tuple

from core.database import db
from core.event_bus import event_bus, EventType
from modules.pruning.interfaces import VersionPrunerPort
from modules.pruning.adapters.mock_adapter import MockVersionPrunerAdapter
from modules.pruning.adapters.sharepoint_adapter import SharePointVersionCleanerAdapter
from modules.pruning.models import (
    FilePruningPlan,
    PruningJobSummary,
    PruningProgressUpdate,
)
from modules.sites.registry import site_registry

logger = logging.getLogger(__name__)


class PruningService:
    """Servicio de Dominio para la Poda y Simulación de Versiones Históricas.
    
    Implementa:
    - Inyección de dependencias mediante el puerto VersionPrunerPort.
    - Concurrencia multihilo con ThreadPoolExecutor.
    - Aislamiento estricto por site_key.
    - Notificaciones en tiempo real al EventBus y seguimiento de progreso de jobs.
    """

    def __init__(self, adapter: Optional[VersionPrunerPort] = None):
        self.adapter = adapter or MockVersionPrunerAdapter()
        self._jobs: Dict[str, dict] = {}

    def get_job_status(self, job_id: str) -> Optional[dict]:
        """Obtiene el estado actual de un job de depuración."""
        return self._jobs.get(job_id)

    def get_latest_job_for_site(self, site_key: str) -> Optional[dict]:
        """Obtiene el último job registrado para un sitio específico."""
        site_jobs = [j for j in self._jobs.values() if j.get("site_key") == site_key]
        if not site_jobs:
            return None
        return site_jobs[-1]

    def start_pruning_job(
        self,
        site_key: str,
        keep_last_n: int = 10,
        is_simulation: bool = True,
        max_workers: int = 4,
        trigger_type: str = "manual",
        triggered_by: str = "manual"
    ) -> str:
        """Inicia el proceso de poda en segundo plano y retorna el job_id inmediatamente."""
        import threading
        job_id = f"job_prune_{uuid.uuid4().hex[:8]}"
        site_def = site_registry.get(site_key) or site_registry.get_by_slug(site_key)
        site_name = site_def.name if site_def else "Sitio Desconocido"
        effective_site_key = site_def.site_key if site_def else site_key

        with db.session_scope() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT COUNT(*) FROM files
                WHERE site_key = ? AND status = 'active' AND version_count > 0
            """, (effective_site_key,))
            row = cursor.fetchone()
            total_files = row[0] if row else 0

        job_state = {
            "job_id": job_id,
            "site_key": effective_site_key,
            "site_name": site_name,
            "keep_last_n": keep_last_n,
            "status": "running",
            "mode": "simulation" if is_simulation else "real",
            "trigger_type": trigger_type,
            "triggered_by": triggered_by,
            "total_files": total_files,
            "processed_files": 0,
            "total_versions_pruned": 0,
            "total_bytes_freed": 0,
            "total_gb_freed": 0.0,
            "percentage": 0.0,
            "current_file_name": "Iniciando análisis...",
            "message": "Iniciando análisis...",
            "started_at": time.time(),
            "completed_at": None,
            "plans": []
        }
        self._jobs[job_id] = job_state

        def worker():
            try:
                self.run_pruning(
                    site_key=effective_site_key,
                    keep_last_n=keep_last_n,
                    is_simulation=is_simulation,
                    max_workers=max_workers,
                    job_id=job_id,
                    trigger_type=trigger_type,
                    triggered_by=triggered_by
                )
            except Exception as e:
                logger.exception("[%s] Error crítico en segundo plano: %s", job_id, e)
                if job_id in self._jobs:
                    self._jobs[job_id]["status"] = "error"
                    self._jobs[job_id]["message"] = f"Error en la ejecución: {str(e)}"
                    self._jobs[job_id]["completed_at"] = time.time()

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        return job_id

    def run_pruning(
        self,
        site_key: str,
        keep_last_n: int = 10,
        is_simulation: bool = True,
        max_workers: int = 4,
        progress_callback: Optional[Callable[[PruningProgressUpdate], None]] = None,
        job_id: Optional[str] = None,
        trigger_type: str = "manual",
        triggered_by: str = "manual"
    ) -> PruningJobSummary:
        """Ejecuta el proceso de poda o simulación para un sitio específico."""
        start_time = time.time()
        started_iso = datetime.datetime.now().isoformat(timespec="seconds")
        job_id = job_id or f"job_prune_{uuid.uuid4().hex[:8]}"
        mode_str = "simulation" if is_simulation else "real"

        site_def = site_registry.get(site_key) or site_registry.get_by_slug(site_key)
        site_name = site_def.name if site_def else "Sitio Desconocido"
        effective_site_key = site_def.site_key if site_def else site_key

        # 1. Obtener archivos activos con versiones para este sitio
        with db.session_scope() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT drive_id, item_id, name, parent_path, version_count
                FROM files
                WHERE site_key = ? AND status = 'active' AND version_count > 0
                ORDER BY version_count DESC
            """, (effective_site_key,))
            candidate_files = [dict(r) for r in cursor.fetchall()]

            conn.execute("""
                INSERT OR REPLACE INTO pruning_job_logs
                (job_id, site_key, site_name, trigger_type, triggered_by, mode, keep_last_n,
                 status, total_files_analyzed, started_at, message)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?, 'Iniciando análisis...')
            """, (
                job_id, effective_site_key, site_name, trigger_type, triggered_by,
                mode_str, keep_last_n, len(candidate_files), started_iso
            ))

        total_files = len(candidate_files)
        logger.info(
            "[%s] Iniciando poda (Modo: %s, Origen: %s, Sitio: %s, Archivos con versiones: %d, Límite: %d)",
            job_id, mode_str, trigger_type, site_name, total_files, keep_last_n
        )

        if job_id not in self._jobs:
            job_state = {
                "job_id": job_id,
                "site_key": effective_site_key,
                "site_name": site_name,
                "keep_last_n": keep_last_n,
                "status": "running",
                "mode": mode_str,
                "trigger_type": trigger_type,
                "triggered_by": triggered_by,
                "total_files": total_files,
                "processed_files": 0,
                "total_versions_pruned": 0,
                "total_bytes_freed": 0,
                "total_gb_freed": 0.0,
                "percentage": 0.0,
                "current_file_name": "",
                "message": "Iniciando análisis...",
                "started_at": start_time,
                "completed_at": None,
                "plans": []
            }
            self._jobs[job_id] = job_state
        else:
            job_state = self._jobs[job_id]
            job_state["total_files"] = total_files

        if total_files == 0:
            msg_empty = (
                f"Se aplicó simulación de limpieza de versiones, quedaron las últimas {keep_last_n} versiones, total de GB limpiados es : 0.0000 GB"
                if is_simulation else
                f"Se aplicó limpieza exitosa de versiones, quedaron las últimas {keep_last_n} versiones, total de GB limpiados es : 0.0000 GB"
            )
            summary = PruningJobSummary(
                job_id=job_id,
                site_key=effective_site_key,
                site_name=site_name,
                keep_last_n=keep_last_n,
                mode=mode_str,
                total_files_analyzed=0,
                total_files_affected=0,
                total_versions_pruned=0,
                total_bytes_freed=0,
                total_gb_freed=0.0,
                message=msg_empty,
                duration_seconds=0.0
            )
            job_state["status"] = "completed"
            job_state["percentage"] = 100.0
            job_state["message"] = summary.message
            completed_iso = datetime.datetime.now().isoformat(timespec="seconds")
            with db.session_scope() as conn:
                conn.execute("""
                    UPDATE pruning_job_logs
                    SET status = 'completed', message = ?, completed_at = ?, duration_seconds = 0.0
                    WHERE job_id = ?
                """, (summary.message, completed_iso, job_id))
            return summary

        # Determinar el adaptador activo (Mock seguro para simulación o SharePoint real para ejecución)
        if is_simulation:
            active_adapter = self.adapter or MockVersionPrunerAdapter()
        else:
            if self.adapter and self.adapter.is_mutation_enabled():
                active_adapter = self.adapter
            else:
                active_adapter = SharePointVersionCleanerAdapter(mutation_enabled=True)

        logger.info(
            "[%s] Iniciando proceso (Modo: %s, Adaptador: %s, Sitio: %s, Archivos: %d, Límite: %d)",
            job_id, "Simulación" if is_simulation else "REAL", active_adapter.get_mode_name(),
            site_name, total_files, keep_last_n
        )

        total_versions_pruned = 0
        total_bytes_freed = 0
        affected_files_count = 0
        processed_count = 0

        # Función auxiliar para evaluar y podar un archivo en un hilo concurrente
        def process_single_file(f_info: dict) -> Tuple[FilePruningPlan, List[Tuple[str, int, str]]]:
            item_actions: List[Tuple[str, int, str]] = []
            try:
                plan = active_adapter.evaluate_file(
                    site_key=effective_site_key,
                    drive_id=f_info["drive_id"],
                    item_id=f_info["item_id"],
                    file_name=f_info["name"],
                    parent_path=f_info["parent_path"] or "",
                    keep_last_n=keep_last_n
                )
                if plan.has_prunable_versions:
                    if not is_simulation and active_adapter.is_mutation_enabled():
                        for v in plan.versions_to_prune:
                            ok = active_adapter.prune_version(
                                site_key=effective_site_key,
                                drive_id=plan.drive_id,
                                item_id=plan.item_id,
                                version_id=v.version_id,
                                file_path=f"{plan.parent_path}/{plan.file_name}"
                            )
                            item_actions.append((v.version_id, v.size_bytes, "pruned" if ok else "failed"))
                    else:
                        for v in plan.versions_to_prune:
                            item_actions.append((v.version_id, v.size_bytes, "simulated"))
                return plan, item_actions
            except Exception as e:
                logger.error("Error procesando archivo %s en poda: %s", f_info.get("name"), e)
                return FilePruningPlan(
                    drive_id=f_info.get("drive_id", ""),
                    item_id=f_info.get("item_id", ""),
                    file_name=f_info.get("name", ""),
                    parent_path=f_info.get("parent_path") or "",
                    total_versions=0,
                    keep_last_n=keep_last_n,
                    versions_to_keep=[],
                    versions_to_prune=[],
                    bytes_to_free=0
                ), []

        # 2. Ejecución concurrente con ThreadPoolExecutor
        workers = max(1, min(max_workers, 8))
        pending_log_rows = []
        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_to_file = {
                executor.submit(process_single_file, f): f
                for f in candidate_files
            }

            for future in as_completed(future_to_file):
                plan, item_actions = future.result()
                processed_count += 1

                if plan.has_prunable_versions:
                    affected_files_count += 1
                    pruned_count = len(plan.versions_to_prune)
                    total_versions_pruned += pruned_count
                    total_bytes_freed += plan.bytes_to_free

                    now_log = datetime.datetime.now().isoformat(timespec="seconds")
                    for vid, vsize, vstatus in item_actions:
                        pending_log_rows.append((
                            job_id, effective_site_key, plan.drive_id, plan.item_id,
                            plan.file_name, plan.parent_path, vid, vsize, mode_str, vstatus, now_log
                        ))

                if len(pending_log_rows) >= 50:
                    try:
                        with db.session_scope() as conn:
                            conn.executemany("""
                                INSERT INTO pruning_item_logs
                                (job_id, site_key, drive_id, item_id, file_name, parent_path,
                                 version_id, size_bytes, mode, action_status, logged_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """, pending_log_rows)
                        pending_log_rows.clear()
                    except Exception as log_err:
                        logger.warning("Error guardando lote de pruning_item_logs: %s", log_err)

                pct = round((processed_count / total_files) * 100, 1)
                job_state["processed_files"] = processed_count
                job_state["total_versions_pruned"] = total_versions_pruned
                job_state["total_bytes_freed"] = total_bytes_freed
                job_state["total_gb_freed"] = round(total_bytes_freed / (1024 ** 3), 4)
                job_state["percentage"] = pct
                job_state["current_file_name"] = plan.file_name

                update = PruningProgressUpdate(
                    job_id=job_id,
                    site_key=effective_site_key,
                    processed_files=processed_count,
                    total_files=total_files,
                    pruned_versions_count=total_versions_pruned,
                    freed_bytes=total_bytes_freed,
                    percentage=pct,
                    status="running",
                    current_file_name=plan.file_name
                )

                if progress_callback:
                    try:
                        progress_callback(update)
                    except Exception as cb_err:
                        logger.warning("Error en progress_callback: %s", cb_err)

        duration = round(time.time() - start_time, 2)
        total_gb = round(total_bytes_freed / (1024 ** 3), 4)

        if is_simulation:
            msg = (
                f"Se aplicó simulación de limpieza de versiones, "
                f"quedaron las últimas {keep_last_n} versiones, "
                f"total de GB limpiados es : {total_gb:.4f} GB"
            )
        else:
            msg = (
                f"Se aplicó limpieza exitosa de versiones, "
                f"quedaron las últimas {keep_last_n} versiones, "
                f"total de GB limpiados es : {total_gb:.4f} GB"
            )

        summary = PruningJobSummary(
            job_id=job_id,
            site_key=effective_site_key,
            site_name=site_name,
            keep_last_n=keep_last_n,
            mode=mode_str,
            total_files_analyzed=total_files,
            total_files_affected=affected_files_count,
            total_versions_pruned=total_versions_pruned,
            total_bytes_freed=total_bytes_freed,
            total_gb_freed=total_gb,
            message=msg,
            duration_seconds=duration
        )

        job_state["status"] = "completed"
        job_state["completed_at"] = time.time()
        job_state["percentage"] = 100.0
        job_state["message"] = msg
        job_state["summary"] = summary.to_dict()

        completed_iso = datetime.datetime.now().isoformat(timespec="seconds")
        try:
            with db.session_scope() as conn:
                if pending_log_rows:
                    conn.executemany("""
                        INSERT INTO pruning_item_logs
                        (job_id, site_key, drive_id, item_id, file_name, parent_path,
                         version_id, size_bytes, mode, action_status, logged_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, pending_log_rows)
                    pending_log_rows.clear()

                conn.execute("""
                    UPDATE pruning_job_logs
                    SET status = 'completed',
                        total_files_analyzed = ?,
                        total_files_affected = ?,
                        total_versions_pruned = ?,
                        total_bytes_freed = ?,
                        total_gb_freed = ?,
                        duration_seconds = ?,
                        message = ?,
                        completed_at = ?
                    WHERE job_id = ?
                """, (
                    total_files, affected_files_count, total_versions_pruned,
                    total_bytes_freed, total_gb, duration, msg, completed_iso, job_id
                ))
        except Exception as db_err:
            logger.warning("Error persistiendo resumen final de poda en SQLite: %s", db_err)

        if not is_simulation:
            try:
                event_bus.publish(EventType.STORAGE_RECALCULATED, {
                    "site_key": effective_site_key,
                    "mode": "real_pruning",
                    "total_versions_pruned": total_versions_pruned,
                    "total_bytes_freed": total_bytes_freed,
                    "keep_last_n": keep_last_n
                }, site_key=effective_site_key)
            except Exception as eb_err:
                logger.warning("Error publicando STORAGE_RECALCULATED en EventBus: %s", eb_err)

        logger.info(
            "[%s] Finalizado con éxito en %.2fs: %d versiones procesadas, %.4f GB liberados",
            job_id, duration, total_versions_pruned, total_gb
        )

        return summary


# Instancia por defecto del servicio utilizando el Mock Adapter (seguro / cero mutación)
pruning_service = PruningService(adapter=MockVersionPrunerAdapter())
