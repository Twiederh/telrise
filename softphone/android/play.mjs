#!/usr/bin/env node
// Google Play über die API (androidpublisher v3) mit dem Dienstkonto ~/.telrise-android/play-dienstkonto.json.
//   node play.mjs                                      Stand aller Tracks
//   node play.mjs <datei.aab> <track>[,<track>] [de.txt en.txt]   hochladen und in den Tracks veröffentlichen
// Tracks: internal (interner Test), alpha (geschlossener Test), beta, production. Builds mit -Pauto=1 nur internal und alpha.
import fs from 'fs'; import crypto from 'crypto'; import os from 'os'; import path from 'path'; import { fileURLToPath } from 'url';
const hier = path.dirname(fileURLToPath(import.meta.url));
const paket = fs.readFileSync(path.join(hier, 'lokal.properties'), 'utf8').match(/^telrise\.applicationId=(.+)$/m)?.[1].trim() ?? 'org.telrise.softphone';
const k = JSON.parse(fs.readFileSync(path.join(os.homedir(), '.telrise-android/play-dienstkonto.json')));
const e = o => Buffer.from(JSON.stringify(o)).toString('base64url'), t = Math.floor(Date.now() / 1000);
const u = e({ alg: 'RS256', typ: 'JWT' }) + '.' + e({ iss: k.client_email, scope: 'https://www.googleapis.com/auth/androidpublisher', aud: k.token_uri, iat: t, exp: t + 3000 });
const r = await fetch(k.token_uri, { method: 'POST', body: new URLSearchParams({ grant_type: 'urn:ietf:params:oauth:grant-type:jwt-bearer', assertion: u + '.' + crypto.sign('sha256', Buffer.from(u), k.private_key).toString('base64url') }) });
const token = (await r.json()).access_token; if (!token) { console.error('keine Anmeldung bei Google'); process.exit(1); }
const basis = `/androidpublisher/v3/applications/${paket}/edits`;
async function api(m, p, body, typ = 'application/json') {
  const x = await fetch('https://androidpublisher.googleapis.com' + p, { method: m, headers: { Authorization: 'Bearer ' + token, 'Content-Type': typ }, body: body && typ === 'application/json' ? JSON.stringify(body) : body });
  const s = await x.text(); if (!x.ok) throw new Error(`${m} ${p}: ${x.status} ${s}`); return s ? JSON.parse(s) : {};
}
const { id } = await api('POST', basis, {});
const [aab, tracks, de, en] = process.argv.slice(2);
try {
  if (!aab) { console.log(JSON.stringify((await api('GET', `${basis}/${id}/tracks`)).tracks, null, 1)); await api('DELETE', `${basis}/${id}`); process.exit(); }
  const b = await api('POST', `/upload${basis}/${id}/bundles?uploadType=media`, fs.readFileSync(aab), 'application/octet-stream');
  console.log('hochgeladen: Build', b.versionCode);
  const text = [['de-DE', de], ['en-US', en]].filter(x => x[1]).map(([language, f]) => ({ language, text: fs.readFileSync(f, 'utf8').trim() }));
  for (const track of tracks.split(',')) {
    await api('PUT', `${basis}/${id}/tracks/${track}`, { track, releases: [{ versionCodes: [String(b.versionCode)], status: 'completed', releaseNotes: text }] });
    console.log('Track', track);
  }
  await api('POST', `${basis}/${id}:commit`);
  console.log('veröffentlicht bzw. zur Prüfung eingereicht');
} catch (f) { console.error(String(f)); await api('DELETE', `${basis}/${id}`).catch(() => {}); process.exit(1); }
