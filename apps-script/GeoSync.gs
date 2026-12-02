/**
 * GeoSync.gs: pulls the geography links from the public repo into the Sheet.
 *
 * The repo is the source of truth (geo/agency_geo.csv, append-only). This script
 * only reads its published sync files and writes:
 *   - three columns on the main tab, matched by UID: PRIMARY_GEOID, GEO_PRECISION, GEO_STATUS
 *   - `_geo`           one row per agreement: class, status, primary geography, counties
 *   - `_geo_worklist`  open items; your `chosen_geoid` / `evidence` entries are kept
 *                      across syncs until the repo resolves the item
 *   - `_geo_sync_log`  one row per run
 *
 * Setup:
 *   1. Paste this file into Extensions -> Apps Script, set MAIN_SHEET below.
 *   2. Run syncGeo() once and approve access (it needs to fetch from GitHub).
 *   3. Run installGeoSyncTrigger() to sync every morning.
 *   4. To send worklist decisions back: File -> Share -> Publish to web ->
 *      `_geo_worklist` as CSV. Save that URL as the repo variable
 *      SHEET_PICKS_CSV_URL (Settings -> Secrets and variables -> Actions -> Variables).
 *
 * The nightly `_events` snapshot diff should ignore GEO_SYNC_COLUMNS, so a
 * re-link is not logged as an agreement change.
 */

const GEO_CONFIG = {
  MAIN_SHEET: 'Combined',        // <- the tab holding the agreement rows (header in row 1)
  UID_HEADER: 'UID',
  BASE_URL: 'https://raw.githubusercontent.com/TitusThrasher/287g-Program-Report/main/geo/sync/',
  // Main-tab column -> field in agency_geo_current.json. Add e.g. JURISDICTION: 'primary_name'.
  COLUMNS: {
    PRIMARY_GEOID: 'primary_geoid',
    GEO_PRECISION: 'geo_precision',
    GEO_STATUS: 'geo_status',
  },
};
const GEO_SYNC_COLUMNS = Object.keys(GEO_CONFIG.COLUMNS);

function syncGeo() {
  const ss = SpreadsheetApp.getActive();
  const doc = JSON.parse(fetchText_('agency_geo_current.json'));
  const byUid = {};
  doc.entries.forEach(e => { byUid[e.uid] = e; });

  const matched = writeMainColumns_(ss, byUid);
  writeGeoTab_(ss, doc.entries);
  const open = writeWorklist_(ss, Utilities.parseCsv(fetchText_('worklist.csv')));

  const log = sheet_(ss, '_geo_sync_log', ['synced_at', 'source_generated_at', 'agreements', 'matched_rows', 'worklist', 'status_counts']);
  log.appendRow([new Date(), doc.generated_at, doc.agreements, matched, open, JSON.stringify(doc.status_counts)]);
}

function installGeoSyncTrigger() {
  ScriptApp.getProjectTriggers()
    .filter(t => t.getHandlerFunction() === 'syncGeo')
    .forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('syncGeo').timeBased().everyDays(1).atHour(6).create();
}

// --- main tab: only the sync columns are written --------------------------------

function writeMainColumns_(ss, byUid) {
  const sh = ss.getSheetByName(GEO_CONFIG.MAIN_SHEET);
  if (!sh) throw new Error('No tab named ' + GEO_CONFIG.MAIN_SHEET + ': set GEO_CONFIG.MAIN_SHEET');
  let header = sh.getRange(1, 1, 1, sh.getLastColumn()).getValues()[0].map(String);
  const uidCol = header.indexOf(GEO_CONFIG.UID_HEADER);
  if (uidCol < 0) throw new Error('No ' + GEO_CONFIG.UID_HEADER + ' column on ' + GEO_CONFIG.MAIN_SHEET);

  // Add any missing sync column at the right edge; never move existing columns.
  GEO_SYNC_COLUMNS.forEach(name => {
    if (header.indexOf(name) < 0) {
      sh.getRange(1, header.length + 1).setValue(name);
      header.push(name);
    }
  });
  const n = sh.getLastRow() - 1;
  if (n < 1) return 0;
  const uids = sh.getRange(2, uidCol + 1, n, 1).getValues().map(r => String(r[0]).trim());
  let matched = 0;
  uids.forEach(u => { if (byUid[u]) matched++; });

  GEO_SYNC_COLUMNS.forEach(name => {
    const field = GEO_CONFIG.COLUMNS[name];
    const values = uids.map(u => [byUid[u] ? (byUid[u][field] ?? '') : (u ? 'not_in_repo' : '')]);
    sh.getRange(2, header.indexOf(name) + 1, n, 1).setValues(values);
  });
  return matched;
}

// --- _geo: one row per agreement ------------------------------------------------

function writeGeoTab_(ss, entries) {
  const cols = ['uid', 'state', 'agency', 'agreement_status', 'jurisdiction_class', 'geo_status',
                'primary_geoid', 'primary_level', 'primary_name', 'geo_precision', 'method',
                'serves', 'counties', 'worklist_reason'];
  const rows = entries.map(e => cols.map(c => Array.isArray(e[c]) ? e[c].join(';') : (e[c] ?? '')));
  const sh = sheet_(ss, '_geo', cols);
  replaceBody_(sh, cols.length, rows);
}

// --- _geo_worklist: keep the user's picks ---------------------------------------

function writeWorklist_(ss, csv) {
  const pickCols = ['chosen_geoid', 'geo_level', 'role', 'evidence'];
  const head = csv[0];
  const cols = head.concat(pickCols);
  const sh = sheet_(ss, '_geo_worklist', cols);

  // Remember picks already typed, by uid.
  const kept = {};
  if (sh.getLastRow() > 1) {
    const old = sh.getRange(1, 1, sh.getLastRow(), sh.getLastColumn()).getValues();
    const h = old[0].map(String);
    const ui = h.indexOf('uid');
    old.slice(1).forEach(r => {
      const pick = pickCols.map(c => (h.indexOf(c) >= 0 ? r[h.indexOf(c)] : ''));
      if (pick.some(v => String(v).trim() !== '')) kept[String(r[ui])] = pick;
    });
  }
  const ui = head.indexOf('uid');
  const rows = csv.slice(1).filter(r => r.length === head.length)
    .map(r => r.concat(kept[r[ui]] || pickCols.map(() => '')));
  replaceBody_(sh, cols.length, rows);
  return rows.length;
}

// --- helpers --------------------------------------------------------------------

function fetchText_(name) {
  const res = UrlFetchApp.fetch(GEO_CONFIG.BASE_URL + name, { muteHttpExceptions: true });
  if (res.getResponseCode() !== 200) throw new Error('Fetch ' + name + ': HTTP ' + res.getResponseCode());
  return res.getContentText();
}

function sheet_(ss, name, header) {
  const sh = ss.getSheetByName(name) || ss.insertSheet(name);
  sh.getRange(1, 1, 1, header.length).setValues([header]).setFontWeight('bold');
  sh.setFrozenRows(1);
  return sh;
}

function replaceBody_(sh, width, rows) {
  const last = sh.getLastRow();
  if (last > 1) sh.getRange(2, 1, last - 1, Math.max(width, sh.getLastColumn())).clearContent();
  if (rows.length) sh.getRange(2, 1, rows.length, width).setValues(rows);
}
