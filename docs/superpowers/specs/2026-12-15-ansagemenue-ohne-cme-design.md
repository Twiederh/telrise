# Ansagemenü im Betrieb ohne CME

Stand 15.12.2026, Teilprojekt 3, Teil A, zweiter Schritt (nach der Voicemail). Gilt für `ANLAGE=asterisk`; mit CME
ändert sich nichts. Mit **(Vorschlag)** markierte Punkte hat Claude festgelegt, Max hat sie noch nicht einzeln
bestätigt.

## Worum es geht

Ein Anrufer auf einer Rufnummer der Anlage hört eine Ansage und wählt per Taste, wohin er will. Max' Vorgabe: Es soll
**genau so funktionieren wie das Sprachmenü mit CME** (Tab Voicemail-Apps, `vmapps.py`). Von einem Menü aus erreicht man
alle Nummern und Dienste der Anlage. Die Ansage wird als **Text** eingegeben und von der Sprachausgabe (Piper) in Ton
umgewandelt.

**Fertig ist es, wenn** ein Anruf von einer Leitung auf einer Rufnummer mit Menü die gesprochene Ansage hört und per
Taste bei einem Anschluss, einer Gruppe, einem Postfach und einem Untermenü landet, eingerichtet nur über die Oberfläche.

## Ziele

- Menüs anlegen, ändern, löschen im Tab Anlage
- Eine Rufnummer kann statt eines Anschlusses oder einer Gruppe ein Menü als Ziel haben
- Gleiches Verhalten wie mit CME, weil es derselbe Code ist

## Nicht dabei

- Zeitpläne (Geschäftszeiten, Feiertage)
- Weiterleiten an Nummern außerhalb der Anlage **(Vorschlag:** ein Anrufer von draußen soll über das Menü nie eine
  Leitung nach draußen belegen können; mit CME geht das, dort wählt die CME)
- Postfach-Abfrage aus dem Menü (`*98`), Halten-Holen (`*8`)
- Warteschlange und Konferenz als Tastenziel: kommen mit ihren eigenen Bausteinen dazu
- Hochladen einer Audiodatei als Ansage **(Vorschlag:** ohne CME nur Text; mit CME bleibt das Hochladen wie es ist)

## Darf nicht passieren

- Das Sprachmenü mit CME verhält sich anders als vorher. Der erzeugte Wählplan mit CME bleibt Zeichen für Zeichen gleich.
- Ein Anrufer von draußen kommt über das Menü nach draußen, an `*98`, `*8`, `110`/`112` oder in einen Kontext mit Rechten
  eines Anschlusses.
- Ändern eines Menüs startet Asterisk neu oder trennt Gespräche.
- Ein Anschluss, eine Gruppe, ein Postfach oder ein Menü, das in einem Menü als Ziel steht, wird gelöscht, und das Menü
  zeigt dann ins Leere.

## Verhalten (wie mit CME)

Je Menü:

| Feld | Werte |
|---|---|
| Name | wie mit CME (`RE_NAME`) |
| Nummer | interne Nummer des Menüs. **Ohne CME Pflicht** (Vorschlag), weil Rufnummern und Postfächer in der Anlage über die Nummer auf ihr Ziel zeigen. Muss frei sein unter Anschlüssen, Gruppen und Menüs. |
| Ansage | Text (höchstens 1500 Zeichen), Stimme, Tempo 0,7–1,4 — wie mit CME |
| Wartezeit auf eine Taste | 1–30 s, Vorgabe 5 |
| Wiederholungen | 1–5, Vorgabe 2 |
| Durchwahl | an/aus: Anrufer kann die Nummer eines Anschlusses oder einer Gruppe direkt tippen |
| Tasten 0–9, *, # | je eine Aktion |
| Keine Eingabe / falsche Eingabe | Aktion nach den Wiederholungen, Vorgabe Auflegen |

Aktionen ohne CME:

| Aktion | Ziel | Wirkung |
|---|---|---|
| Durchstellen | Anschluss oder Gruppe der Anlage (Auswahlliste, keine freie Nummer) | klingelt wie ein direkter Anruf auf die Nummer, mit deren Klingelzeit und danach deren Postfach |
| Untermenü | anderes Menü | springt dorthin |
| Voicemail | eingeschaltetes Postfach | Anrufer spricht eine Nachricht auf, ohne vorher zu klingeln |
| Ansage wiederholen | – | nicht bei „keine/falsche Eingabe“ |
| Auflegen | – | „Auf Wiederhören“, dann auflegen |

- Ein Menü ist auch intern erreichbar, wenn ein Gerät seine Nummer wählt.
- Hat ein Menü noch keine Ansage (Sprachausgabe gescheitert), hört der Anrufer einen Piepton, wie mit CME.
- Durchgestellte Anrufe tragen die Nummer des Anrufers von draußen, wie bei direkten Anrufen.

## Bedienung

- Tab Anlage, neue Karte „Ansagemenüs“: Liste mit Name, Nummer, Ansage (▶ anhören), Rufnummern, die darauf zeigen;
  Bearbeiten, Löschen.
- Der Editor ist derselbe wie im Tab mit CME (Tasten-Tabelle, Durchwahl, Wartezeit, Wiederholungen, Textfeld mit Stimme,
  Tempo, „Probehören“). Ohne CME fehlt nur das Hochladen, und als Durchstell-Ziel gibt es eine Auswahlliste statt einer
  freien Nummer.
- Der Ansagetext ist Pflicht. Beim Speichern mit geändertem Text erzeugt telrise die Ansage neu. Reihenfolge
  **(Vorschlag)**: erst Menü und Wählplan speichern, dann die Ansage erzeugen. Scheitert die Sprachausgabe, bleibt das
  Menü gespeichert, die alte Ansage bleibt (oder Piepton, wenn es keine gab), und der Editor zeigt den Fehler mit
  „Ansage erneut erzeugen“. Die erste Nutzung einer Stimme lädt sie aus dem
  Internet (60–110 MB), wie mit CME; das dauert und wird angezeigt.
- Rufnummern: Als Ziel stehen Anschlüsse, Gruppen und Menüs zur Auswahl.
- Löschen eines Menüs, Anschlusses, einer Gruppe oder das Ausschalten eines Postfachs, das noch Ziel eines Menüs oder
  einer Rufnummer ist, wird mit „Wird noch benutzt: …“ abgelehnt, wie heute bei Rufnummern.

## Aufbau (Weg: gemeinsamer Kern)

Mit Max abgestimmt: Der Kern des Sprachmenüs kommt aus `vmapps.py` in ein eigenes Modul, das beide Betriebsarten
benutzen. Vorbild ist `nachrichten.py` bei der Voicemail.

Erwogen und verworfen:
- **Neu im Tab Anlage, CME-Code unberührt:** kein Risiko für die laufende Anlage, aber Prüfung, Wählplan und Oberfläche
  doppelt, und sie laufen auseinander. Max will ausdrücklich dasselbe Verhalten.
- **`vmapps.py` im Betrieb ohne CME mitladen:** schreibt Dial-Peers auf die CME und speichert in einem eigenen Dokument;
  Rufnummern und Menüs ließen sich nicht sauber verknüpfen.

In den gemeinsamen Kern gehören:
- Prüfen der Eingaben eines Menüs (heute `ivr_input`), mit den erlaubten Aktionen und Zielen als Parameter
- Erzeugen der Kontexte `[ivr-<id>]` (heute in `extensions`), mit dem Wählplan-Text je Aktion als Parameter
  (`action_lines`/`dial_target` unterscheiden sich je Betriebsart)
- Sprachausgabe und Umrechnung (`tts_input`, `synthesize`, `to_phone`, `tts_info`); `recording.py` benutzt sie weiter
- Der Editor in der Oberfläche als eigenes Skript, das `vmapps.js` und `anlage.js` einbinden

Ohne CME:
- Menüs liegen in einer neuen Tabelle der Datenbank (Schema dem Builder überlassen). Nur telrise schreibt.
- `waehlplan.py` erzeugt die Menü-Kontexte mit in `extensions_anlage.conf`, und `[von-geraet]` bekommt je Menü die
  Nummer. Eine Rufnummer mit Menü als Ziel springt in den Menü-Kontext statt nach `klingeln`.
- Durchstellen springt auf die **ausdrücklich erzeugte** Zeile der Nummer in `[von-geraet]`, nie auf ein Muster: Die
  Muster dort (`_+X.`, `_0X.`, `_[1-9]XXXX!`, `_11X`) führen nach draußen. Der Wählplan darf nur Ziele enthalten, die es
  gibt; fehlt eins, wird es nicht erzeugt (Auflegen) statt auf ein Muster zu fallen.
- Durchwahl ohne CME: nur die Nummern der Anschlüsse und Gruppen, wie mit CME nur die internen.
- Ansagen als `sounds/ivr-<id>.wav` im Volume `config` (`/etc/asterisk/cme`), das Asterisk schon liest.
- Neu geladen wird nur der Wählplan (`dialplan reload`), wie bei den Postfächern.

Mit CME:
- `vmapps.py` benutzt den Kern; API, Oberfläche, Datenablage (`telrise-apps`) und Dial-Peers bleiben, wie sie sind.

## Prüfen

- Python-Test: Wählplan mit CME für eine Beispielkonfiguration vorher/nachher identisch (vor dem Umbau aufnehmen).
- Python-Tests für Prüfung und Wählplan ohne CME, besonders: Ziel fehlt, Durchwahl, Kreis aus Untermenüs, Name mit
  Sonderzeichen.
- Abläufe auf der Testanlage (`tests/anlage/los.sh`, Testtelefon kann schon DTMF senden): Anruf vom simulierten Amt
  auf Rufnummer mit Menü → Taste → Anschluss klingelt; → Postfach; → Untermenü; keine Eingabe; falsche Eingabe;
  Durchwahl; Versuch, per Durchwahl oder Taste nach draußen, an `*98` oder `110` zu kommen, endet ohne Anruf am Amt.
- Die Testanlage hat kein Internet: Die Sprachausgabe wird dort durch eine feste Testdatei ersetzt.
- Danach am echten Anschluss (Deutsche Giganetz) mit Max: Tasten vom Handy kommen an.

## Risiken

- Tasten über die echte Leitung: Ob der Provider DTMF als RFC 4733 schickt, ist ungeprüft. Fällt der Test aus, braucht
  die Leitung eine andere DTMF-Einstellung in `pjsip`.
- Umbau von `vmapps.py` trifft die laufende Anlage. Abhilfe: Vergleichstest des Wählplans, Test mit CME vor dem Merge.

## Danach: Spracherkennung (eigener Schritt, eigener Entwurf)

Mit Max besprochen am 15.12., nicht Teil dieses Entwurfs:
- Der Anrufer kann statt einer Taste auch sprechen: die Stichworte eines Menüpunkts oder den Namen eines Anschlusses
  oder einer Gruppe (Durchwahl per Name, ohne dass jemand Namen pflegt). Tasten gehen immer weiter.
- Erkennung lokal mit Vosk (deutsches Modell, etwa 50 MB) und einer Wortliste je Menü: schnell und genau genug.
  Whisper ist dafür zu langsam (absichtlich gedrosselt), Cloud-Dienste schicken Stimmen nach draußen.
- Weil der Kern gemeinsam ist, bekäme auch das Menü mit CME die Erkennung.

Für diesen Schritt heißt das nur: Die Daten eines Menüpunkts müssen später Stichworte aufnehmen können, ohne dass sich
Ablage oder Wählplan grundlegend ändern. Keine Oberfläche und kein Code dafür jetzt.

## Dem Builder überlassen

Schema der Tabelle, Name und Schnittstelle des Kernmoduls, wie der Editor zwischen den Betriebsarten umschaltet,
Nummerierung der Abläufe.
