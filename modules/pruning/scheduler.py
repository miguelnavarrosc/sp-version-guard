"""Worker programador en segundo plano para la poda automática de versiones por sitio."""
import datetime
import logging
import threading
import time
from typing import Optional

from core.database import db
from modules.pruning.service import pruning_service
from modules.sites.registry import site_registry

logger = logging.getLogger(__name__)


class PruningSchedulerWorker(threading.Thread):
    """Hilo demonio que evalúa las programaciones de poda automática en SQLite."""

    def __init__(self, check_interval_seconds: int = 20):
        super().__init__(name="PruningSchedulerWorker", daemon=True)
        self.check_interval_seconds = max(5, check_interval_seconds)
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._run_lock = threading.Lock()

    def wake_up(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()

    def run(self) -> None:
        logger.info("PruningSchedulerWorker iniciado (intervalo de revisión: %ds)", self.check_interval_seconds)
        while not self._stop_event.is_set():
            try:
                self.check_and_run_due_schedules()
            except Exception:
                logger.exception("Error inesperado en PruningSchedulerWorker")
            self._wake.wait(self.check_interval_seconds)
            self._wake.clear()

    def check_and_run_due_schedules(self, now_dt: Optional[datetime.datetime] = None) -> list[str]:
        """Evalúa si existen sitios cuya programación coincida con el día/hora actual."""
        now_dt = now_dt or datetime.datetime.now()
        current_weekday = str(now_dt.weekday())  # 0=Lunes .. 4=Viernes .. 6=Domingo
        current_hhmm = now_dt.strftime("%H:%M")
        current_slot = now_dt.strftime("%Y-%m-%d %H:%M")

        executed_jobs: list[str] = []

        with self._run_lock:
            with db.session_scope() as conn:
                rows = conn.execute("""
                    SELECT site_key, enabled, mode, keep_last_n, days_of_week, run_time, last_run_slot
                    FROM pruning_schedules
                    WHERE enabled = 1
                """).fetchall()

            for row in rows:
                site_key = row["site_key"]
                days = [d.strip() for d in (row["days_of_week"] or "").split(",") if d.strip()]
                run_time = (row["run_time"] or "").strip()
                last_slot = row["last_run_slot"] or ""

                if current_weekday not in days:
                    continue
                if run_time != current_hhmm:
                    continue
                if last_slot == current_slot:
                    continue

                # Verificar que el sitio esté activo
                site_def = site_registry.get(site_key)
                if not site_def:
                    continue
                if getattr(site_def, "status", getattr(site_def, "_db_status", "active")) != "active":
                    continue

                is_simulation = (row["mode"] or "simulation") != "real"
                keep_last_n = max(1, min(100, int(row["keep_last_n"] or 10)))

                # Marcar slot antes de lanzar para evitar doble ejecución
                now_iso = now_dt.isoformat(timespec="seconds")
                with db.session_scope() as conn:
                    conn.execute("""
                        UPDATE pruning_schedules
                        SET last_run_slot = ?, last_run_at = ?, last_status = 'running',
                            last_message = 'Ejecución automática iniciada por scheduler'
                        WHERE site_key = ?
                    """, (current_slot, now_iso, site_key))

                job_id = self._launch_scheduled_job(
                    site_key=site_key,
                    keep_last_n=keep_last_n,
                    is_simulation=is_simulation,
                    triggered_by="scheduler"
                )
                executed_jobs.append(job_id)

        return executed_jobs

    def run_schedule_now(self, site_key: str, triggered_by: str = "admin") -> str:
        """Ejecuta inmediatamente la política configurada para un sitio (útil para probar el worker)."""
        with db.session_scope() as conn:
            row = conn.execute("""
                SELECT site_key, mode, keep_last_n
                FROM pruning_schedules
                WHERE site_key = ?
            """, (site_key,)).fetchone()

        if row:
            is_simulation = (row["mode"] or "simulation") != "real"
            keep_last_n = max(1, min(100, int(row["keep_last_n"] or 10)))
        else:
            is_simulation = True
            keep_last_n = 10

        now_iso = datetime.datetime.now().isoformat(timespec="seconds")
        with db.session_scope() as conn:
            conn.execute("""
                INSERT INTO pruning_schedules (site_key, enabled, mode, keep_last_n, last_run_at, last_status, last_message, updated_at, updated_by)
                VALUES (?, 0, ?, ?, ?, 'running', 'Prueba manual del worker iniciada', ?, ?)
                ON CONFLICT(site_key) DO UPDATE SET
                    last_run_at = excluded.last_run_at,
                    last_status = 'running',
                    last_message = 'Prueba manual del worker iniciada'
            """, (site_key, "simulation" if is_simulation else "real", keep_last_n, now_iso, now_iso, triggered_by))

        return self._launch_scheduled_job(
            site_key=site_key,
            keep_last_n=keep_last_n,
            is_simulation=is_simulation,
            triggered_by=f"scheduler:{triggered_by}"
        )

    def _launch_scheduled_job(
        self,
        site_key: str,
        keep_last_n: int,
        is_simulation: bool,
        triggered_by: str
    ) -> str:
        logger.info(
            "[Scheduler] Disparando poda programada (Sitio: %s, Modo: %s, Conservar: %d, Origen: %s)",
            site_key, "Simulación" if is_simulation else "REAL", keep_last_n, triggered_by
        )
        job_id = pruning_service.start_pruning_job(
            site_key=site_key,
            keep_last_n=keep_last_n,
            is_simulation=is_simulation,
            max_workers=4,
            trigger_type="scheduled",
            triggered_by=triggered_by
        )

        # Hilo ligero de seguimiento para actualizar el estado final en pruning_schedules
        def _track_completion():
            for _ in range(720):  # máx 1 hora
                time.sleep(0.5)
                job = pruning_service.get_job_status(job_id)
                if not job:
                    break
                if job.get("status") in ("completed", "error"):
                    with db.session_scope() as conn:
                        conn.execute("""
                            UPDATE pruning_schedules
                            SET last_status = ?, last_message = ?
                            WHERE site_key = ?
                        """, (job.get("status"), job.get("message", ""), site_key))
                    break

        t = threading.Thread(target=_track_completion, daemon=True)
        t.start()
        return job_id


pruning_scheduler = PruningSchedulerWorker()
