<?php
// Zählt Seitenaufrufe: je Tag und Seite nur eine Zahl, keine IP-Adressen, keine Cookies, keine Browserdaten.
// thema.js und demo-api.js melden den Pfad der Seite per POST. Auswerten: website/werkzeug/aufrufe.py
declare(strict_types=1);
date_default_timezone_set('Europe/Berlin');

// Als PHP-Datei mit exit am Anfang, damit der Stand über das Web nicht lesbar ist
const STAND = __DIR__ . '/stand.php';
const KOPF = "<?php exit; ?>\n";

header('Cache-Control: no-store');
if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {
    http_response_code(404);
    exit;
}
http_response_code(204);
$herkunft = parse_url($_SERVER['HTTP_ORIGIN'] ?? '', PHP_URL_HOST);
if (!in_array($herkunft, ['telrise.de', 'www.telrise.de'], true)) {
    exit;
}
$seite = (string)file_get_contents('php://input', false, null, 0, 100);
// Nur Seiten, die es gibt: sonst könnte jeder die Datei mit erfundenen Pfaden füllen
if (!preg_match('~^/(?:[a-z-]+/){0,3}$~D', $seite) || !is_file(dirname(__DIR__) . $seite . 'index.html')) {
    exit;
}
$f = fopen(STAND, 'c+');
if (!$f || !flock($f, LOCK_EX)) {
    exit;
}
$roh = (string)stream_get_contents($f);
$z = json_decode(substr($roh, strlen(KOPF)), true);
if ($roh !== '' && !is_array($z)) {
    exit;           // beschädigt: nicht überschreiben
}
$tag = date('Y-m-d');
$z[$tag][$seite] = ($z[$tag][$seite] ?? 0) + 1;
$neu = KOPF . json_encode($z, JSON_UNESCAPED_SLASHES);
rewind($f);
fwrite($f, $neu);
ftruncate($f, strlen($neu));
fclose($f);
