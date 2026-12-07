// Pure JavaScript unit tests; no browser, real server, or SharePoint access.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function dashboard() {
    const ids = ['metricTotal','metricActive','metricVersions','metricResidual','metricOverlap',
        'metricItems','metricCoverage','metricRecycle','metricCoverageSub','coverageBarFill','metricIdentified',
        'itemsPageInfo','itemsPageBadge','pageDirectInput','btnFirstPage','btnPreviousPage','btnNextPage','btnLastPage','paginationPages'];
    const elements = Object.fromEntries(ids.map(id => [id, {textContent:'', innerHTML:'', style:{}, disabled:false, value:'', max:''}]));
    const timers = [];
    const document = {
        getElementById: id => elements[id] || null,
        querySelector: selector => selector === '[data-site-key]' ? {dataset:{siteKey:'https://tenant.sharepoint.com/sites/Assigned'}} : null,
        querySelectorAll: () => [],
        addEventListener() {},
    };
    const context = {document, window:{}, console, URL, URLSearchParams, setTimeout: fn => {timers.push(fn); return timers.length;}};
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/dashboard.js'),'utf8'), context);
    return {api:context.window.dashboardAPI, elements, timers};
}

test('portal comes from authenticated template, not hardcoded Calidad', () => {
    assert.equal(dashboard().api.siteKey(), 'https://tenant.sharepoint.com/sites/Assigned');
});

test('zero counts and sizes replace previous non-zero values', () => {
    const {api,elements} = dashboard();
    api.updateMetrics({quota_bytes:1000,active_bytes:700,version_bytes:100,item_count:9,recycle_bin_bytes:200});
    api.updateMetrics({quota_bytes:0,active_bytes:0,version_bytes:0,item_count:0,recycle_bin_bytes:0,residual_unidentified_bytes:0,coverage_pct:0});
    assert.equal(elements.metricTotal.textContent,'0 B');
    assert.equal(elements.metricItems.textContent,'0');
    assert.equal(elements.metricResidual.textContent,'0 B');
    assert.equal(elements.metricRecycle.textContent,'0 B');
    assert.equal(elements.metricCoverage.textContent,'0.00%');
});

test('duplicate deletion notifications do not double subtract metrics', () => {
    const {api,elements,timers} = dashboard();
    api.updateMetrics({quota_bytes:1000,active_bytes:500,item_count:5});
    api.removeDocumentRow('same',100);
    api.removeDocumentRow('same',100);
    assert.equal(elements.metricItems.textContent,'5');
    assert.equal(elements.metricActive.textContent,'500 B');
    assert.equal(timers.length,1); // authoritative refresh is coalesced
});

test('SSE reconnect and recycle events request an authoritative refresh', () => {
    let ready, refreshes=0, source;
    const label={textContent:''}, badge={className:''};
    const context={URLSearchParams, document:{
        getElementById:id=>id==='runStatusText'?label:badge,
        addEventListener:(_,callback)=>{ready=callback;}
    },window:{dashboardAPI:{siteKey:()=> 'assigned',refresh:()=>refreshes++},addEventListener(){}},
    EventSource:class {
        constructor(url){this.url=url;this.handlers={};source=this;}
        addEventListener(name,callback){this.handlers[name]=callback;}
        close(){}
    }};
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/js/sse_listener.js'),'utf8'),context);
    ready();
    assert.equal(source.url,'/api/events/stream?site=assigned');
    source.handlers.connected();
    assert.equal(label.textContent,'Canal de eventos conectado');
    source.handlers.RECYCLE_BIN_SYNCED();
    source.handlers.FILE_DELETED();
    assert.equal(refreshes,3);
});

test('metric sizes are formatted in binary base-1024 matching SharePoint Admin standard', () => {
    const {api,elements} = dashboard();
    // 11,924,858,905 bytes is the exact storage reported by Graph
    // In Base 1000 it was 11.92 GB; in Base 1024 it must be 11.11 GB (~11.12 GB in Admin Center)
    api.updateMetrics({
        quota_bytes: 11924858905,
        active_bytes: 9964213622,
        version_bytes: 2413450423,
        item_count: 16979
    });
    assert.equal(elements.metricTotal.textContent, '11.11 GB');
    assert.equal(elements.metricActive.textContent, '9.28 GB');
    assert.equal(elements.metricVersions.textContent, '2.25 GB');
    assert.equal(elements.metricIdentified.textContent, '11.53 GB');
});

test('large storage in terabytes shows in clean GB matching SharePoint Admin', () => {
    const {api,elements} = dashboard();
    api.updateMetrics({
        quota_bytes: 1768002332679, // 1,646.58 GB
        active_bytes: 1132068240597, // 1,054.32 GB
        version_bytes: 72477900000,  // 67.50 GB
        recycle_bin_bytes: 24267588304, // 22.60 GB
        item_count: 45212
    });
    assert.equal(elements.metricTotal.textContent, '1,646.58 GB');
    assert.equal(elements.metricActive.textContent, '1,054.32 GB');
    assert.equal(elements.metricVersions.textContent, '67.50 GB');
    assert.equal(elements.metricRecycle.textContent, '22.60 GB');
    assert.equal(elements.metricIdentified.textContent, '1,144.42 GB');
    assert.equal(elements.metricCoverageSub.textContent, '1,144.42 GB identificados (activo + historial + papelera)');
});

test('pagination renders first 3, clean ellipsis, last 3 and direct jump input for large catalogs', () => {
    const {api, elements} = dashboard();
    // 45,217 items with 6 per page = 7,537 pages
    api.updatePagination({
        page: 1,
        pages: 7537,
        total: 45217,
        page_size: 6,
        start: 1,
        end: 6
    });

    assert.equal(elements.btnFirstPage.disabled, true);
    assert.equal(elements.btnPreviousPage.disabled, true);
    assert.equal(elements.btnNextPage.disabled, false);
    assert.equal(elements.btnLastPage.disabled, false);
    assert.equal(elements.itemsPageBadge.textContent, 'de 7,537');
    assert.equal(elements.pageDirectInput.value, 1);
    assert.equal(elements.pageDirectInput.max, 7537);

    // Verify dynamic page buttons in paginationPages:
    // Should include: 1 (active), 2, 3, 4, ellipsis, 7535, 7536, 7537
    const html = elements.paginationPages.innerHTML;
    assert.ok(html.includes('data-page="1"'));
    assert.ok(html.includes('data-page="2"'));
    assert.ok(html.includes('data-page="3"'));
    assert.ok(html.includes('data-page="4"'));
    assert.ok(!html.includes('½'));
    assert.ok(!html.includes('3768'));
    assert.ok(html.includes('data-page="7535"'));
    assert.ok(html.includes('data-page="7536"'));
    assert.ok(html.includes('data-page="7537"'));
    assert.ok(html.includes('…'));
});

test('pagination when at page 25 centers window around current page', () => {
    const {api, elements} = dashboard();
    api.updatePagination({
        page: 25,
        pages: 7537,
        total: 45217,
        page_size: 6,
        start: 145,
        end: 150
    });

    assert.equal(elements.btnFirstPage.disabled, false);
    assert.equal(elements.btnPreviousPage.disabled, false);
    assert.equal(elements.btnNextPage.disabled, false);
    assert.equal(elements.btnLastPage.disabled, false);
    assert.equal(elements.pageDirectInput.value, 25);

    const html = elements.paginationPages.innerHTML;
    // Current page 25 should be active
    assert.ok(html.includes('data-page="25"'));
    assert.ok(html.includes('class="pagination-btn pagination-page-btn active" data-page="25"'));
    // Windows around P
    assert.ok(html.includes('data-page="24"'));
    assert.ok(html.includes('data-page="26"'));
    // First 3 and Last 3
    assert.ok(html.includes('data-page="1"'));
    assert.ok(html.includes('data-page="7537"'));
});


