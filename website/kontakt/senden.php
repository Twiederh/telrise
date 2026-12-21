<?php
// Kontaktformular: verschickt die Anfrage per PHP mail().
// Empfänger und Absender stehen in konfig.php, die nur auf dem Server liegt:
//   <?php return ['empfaenger' => '…', 'absender' => '…'];
declare(strict_types=1);

function feld(string $name, int $laenge): string {
    $v = $_POST[$name] ?? '';
    $v = is_string($v) ? trim($v) : '';
    // Zeilenumbrüche und Steuerzeichen raus, sonst ließen sich Kopfzeilen einschleusen
    return mb_substr((string)preg_replace('/[\x00-\x1F\x7F]+/', ' ', $v), 0, $laenge, 'UTF-8');
}

function seite(int $status, string $titel, string $text): never {
    http_response_code($status);
    header('Content-Type: text/html; charset=utf-8');
    $farbe = $status === 200 ? '#1b6b34' : '#7a2216';
    $knopf = $status === 200
        ? '<a href="../">Zur Startseite</a>'
        : '<a href="./" onclick="history.back();return false">Zurück zum Formular</a>';
    echo '<!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
       . '<meta name="robots" content="noindex"><link rel="icon" type="image/png" href="../favicon.png"><title>Telrise – ' . $titel . '</title>'
       . '<style>body{margin:0;font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#f5f6f8;color:#1d2330}'
       . 'main{max-width:640px;margin:80px auto;padding:0 24px}a{color:#1f6feb}</style></head>'
       . '<body><main><h1>' . $titel . '</h1><p style="font-size:19px;color:' . $farbe . '">' . $text . '</p><p>' . $knopf . '</p></main></body></html>';
    exit;
}

if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {
    header('Location: ./');
    exit;
}

$danke = 'Ihre Nachricht wurde übermittelt. Ich melde mich zeitnah.';

// Falle: Spam-Programme füllen das versteckte Feld aus
if (feld('website', 100) !== '') {
    seite(200, 'Danke', $danke);
}

$name      = feld('name', 100);
$firma     = feld('firma', 100);
$email     = feld('email', 200);
$telefon   = feld('telefon', 50);
$anliegen  = feld('anliegen', 100);
$nachricht = $_POST['nachricht'] ?? '';
$nachricht = is_string($nachricht) ? mb_substr(trim($nachricht), 0, 10000, 'UTF-8') : '';

if ($name === '' || $anliegen === '' || $nachricht === '' || !isset($_POST['datenschutz'])
    || !filter_var($email, FILTER_VALIDATE_EMAIL)) {
    seite(400, 'Bitte prüfen', 'Bitte füllen Sie alle Pflichtfelder korrekt aus.');
}

$konfig = is_file(__DIR__ . '/konfig.php') ? require __DIR__ . '/konfig.php' : null;
$ok = false;
if (is_array($konfig)) {
    $betreff = "Telrise-Kontaktanfrage: $anliegen – $name";
    $text = "Name: $name\nFirma: $firma\nE-Mail: $email\nTelefon: $telefon\nAnliegen: $anliegen\n\n"
          . "Nachricht:\n$nachricht\n\n---\nIP: " . ($_SERVER['REMOTE_ADDR'] ?? '-') . "\n";
    $ok = mail($konfig['empfaenger'], mb_encode_mimeheader($betreff, 'UTF-8', 'B', "\r\n", 9), $text, [
        'From' => 'Telrise Website <' . $konfig['absender'] . '>',
        'Reply-To' => $email,
        'MIME-Version' => '1.0',
        'Content-Type' => 'text/plain; charset=UTF-8',
        'Content-Transfer-Encoding' => '8bit',
    ]);
}
if ($ok) {
    seite(200, 'Danke', $danke);
}
seite(500, 'Fehler', 'Die Nachricht konnte gerade nicht versendet werden. Bitte versuchen Sie es später noch einmal.');
