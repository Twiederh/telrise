<?php
// Leitet auf die neueste Datei bei GitHub weiter: download/?app=mac, windows, fax-mac, fax-windows
// GitHub kennt für Vorabversionen keinen Link auf die neueste, deshalb wird sie hier gesucht (höchste Build-Nummer).
// Das Ergebnis gilt 10 Minuten (stand.json); antwortet GitHub nicht, gilt das vorige weiter, sonst geht es zur Liste.
declare(strict_types=1);

const REPO = 'Twiederh/telrise';
const LISTE = 'https://github.com/' . REPO . '/releases';
const STAND = __DIR__ . '/stand.json';
const DATEIEN = ['mac' => '~^mac-(\d+)$~', 'windows' => '~^windows-(\d+)$~',
    'fax-mac' => '~^fax-(\d+)$~', 'fax-windows' => '~^fax-(\d+)$~'];
const ENDUNG = ['mac' => '.dmg', 'windows' => '.msi', 'fax-mac' => '.dmg', 'fax-windows' => '.msi'];

function weiter(string $url): never {
    header('Cache-Control: no-store');
    header('Location: ' . $url, true, 302);
    exit;
}

function suchen(): array {
    $c = stream_context_create(['http' => ['timeout' => 8, 'ignore_errors' => false,
        'header' => "User-Agent: website-download\r\nAccept: application/vnd.github+json\r\n"]]);
    $roh = @file_get_contents('https://api.github.com/repos/' . REPO . '/releases?per_page=100', false, $c);
    $neu = $nr = [];
    foreach ((array)json_decode((string)$roh, true) as $r) {
        foreach (DATEIEN as $app => $muster) {
            if (!is_array($r) || !empty($r['draft']) || !preg_match($muster, $r['tag_name'] ?? '', $m)
                || (int)$m[1] <= ($nr[$app] ?? 0)) {
                continue;
            }
            foreach ($r['assets'] ?? [] as $a) {
                $url = $a['browser_download_url'] ?? '';
                if (str_starts_with($url, LISTE . '/download/') && str_ends_with($url, ENDUNG[$app])) {
                    $neu[$app] = $url;
                    $nr[$app] = (int)$m[1];
                }
            }
        }
    }
    return $neu;
}

$app = $_GET['app'] ?? '';
if (!is_string($app) || !isset(DATEIEN[$app])) {
    weiter(LISTE);
}
$stand = is_file(STAND) ? (array)json_decode((string)@file_get_contents(STAND), true) : [];
if (time() - (int)($stand['zeit'] ?? 0) > 600) {
    $stand = ['zeit' => time()] + suchen() + $stand;      // Fehlendes bleibt vom vorigen Stand
    $tmp = STAND . '.' . getmypid();
    if (@file_put_contents($tmp, json_encode($stand, JSON_UNESCAPED_SLASHES)) !== false) {
        @rename($tmp, STAND);
    }
}
weiter($stand[$app] ?? LISTE);
