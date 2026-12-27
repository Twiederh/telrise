// Termin.cs – setzt die Einladung in den offenen Termin: Text ans Ende der Beschreibung (über den Word-Editor von Outlook, die
// Formatierung des übrigen Textes bleibt), Ort nur, wenn er leer ist oder von hier stammt. Eine zweite Wahl ersetzt die erste.
using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace Telrise.Outlook
{
    static class Termin
    {
        // Zwischen diesen Zeilen steht die Einladung; daran wird sie wiedergefunden, auch nach dem Speichern
        static readonly string Anfang = new string('—', 8) + " Konferenz " + new string('—', 8);
        static readonly string Ende = new string('—', 20);

        public static void Einsetzen(object fenster, Einladung e)
        {
            dynamic termin = ((dynamic)fenster).CurrentItem, doc = Text(fenster);
            string alt;
            int pos = Loesen(doc, out alt);
            string vor = "";
            if (pos < 0)
            {
                pos = doc.Content.End - 1;
                string letzter = doc.Paragraphs.Last.Range.Text;
                if ((letzter ?? "").Trim() != "") vor = "\r\r";
            }
            dynamic r = doc.Range(pos, pos);
            r.InsertAfter(vor + Anfang + "\r" + e.Text.Replace("\r", "").Replace("\n", "\r") + "\r" + Ende);
            foreach (Match m in Regex.Matches(e.Text, @"\b(https?://|sip:|tel:)\S+"))
            {
                dynamic h = doc.Range(r.Start, r.End);
                if (m.Length < 250 && h.Find.Execute(m.Value.Replace("^", "^^")))
                {
                    var teile = m.Value.Split(new[] { '#' }, 2);     // # trennt in Word die Sprungmarke ab (Code im Webinar-Link)
                    if (teile.Length == 2 && teile[1] != "") doc.Hyperlinks.Add(h, teile[0], teile[1]);
                    else doc.Hyperlinks.Add(h, teile[0]);
                }
            }
            string ort = termin.Location ?? "";
            if (ort.Trim() == "" || Unserer(ort, alt)) termin.Location = e.Ort;
        }

        public static bool Entfernen(object fenster)
        {
            dynamic termin = ((dynamic)fenster).CurrentItem, doc = Text(fenster);
            string alt;
            if (Loesen(doc, out alt) < 0) return false;
            string ort = termin.Location ?? "";
            if (Unserer(ort, alt)) termin.Location = "";
            return true;
        }

        public static string Betreff(object fenster)
        {
            return ((dynamic)fenster).CurrentItem.Subject ?? "";
        }

        /// <summary>Kennung der Reservierung aus der Einladung in der Beschreibung, "" ohne</summary>
        public static string Kennung(object fenster)
        {
            string text = ((dynamic)Text(fenster)).Content.Text ?? "";
            return Regex.Match(text, "telrise-konferenz:([0-9a-f]{16})").Groups[1].Value;
        }

        /// <summary>Eingeladene mit Mailadresse, ohne Organisator und Räume; bei Exchange steht in Address keine Mailadresse</summary>
        public static List<Moderator> Eingeladene(object fenster)
        {
            const int Erforderlich = 1, Optional = 2;
            const string Smtp = "http://schemas.microsoft.com/mapi/proptag/0x39FE001E";
            var aus = new List<Moderator>();
            dynamic liste = ((dynamic)fenster).CurrentItem.Recipients;
            for (int i = 1; i <= (int)liste.Count; i++)
            {
                dynamic r = liste.Item(i);
                int art = r.Type;
                if (art != Erforderlich && art != Optional) continue;
                string mail = "";
                try
                {
                    r.Resolve();
                    mail = r.Address ?? "";
                    if (!mail.Contains("@")) mail = r.PropertyAccessor.GetProperty(Smtp) ?? "";
                }
                catch (Exception) { }                // nicht auflösbar: fehlt in der Auswahl
                if (mail.Contains("@")) aus.Add(new Moderator { Name = r.Name ?? "", Mail = mail });
            }
            return aus;
        }

        static bool Unserer(string ort, string alt) { return alt != "" && ort.Trim() != "" && alt.Contains(ort.Trim()); }

        static dynamic Text(object fenster)
        {
            object doc = ((dynamic)fenster).WordEditor;
            if (doc == null) throw new Hinweis("Die Beschreibung des Termins lässt sich nicht bearbeiten.");
            return doc;
        }

        /// <summary>Entfernt eine vorhandene Einladung und gibt ihre Stelle zurück, -1 ohne Einladung</summary>
        static int Loesen(dynamic doc, out string alt)
        {
            alt = "";
            dynamic a = doc.Content;
            if (!a.Find.Execute(Anfang)) return -1;
            dynamic z = doc.Range(a.End, doc.Content.End);
            if (!z.Find.Execute(Ende)) return -1;
            dynamic block = doc.Range(a.Start, z.End);
            alt = block.Text ?? "";
            int pos = block.Start;
            block.Delete();
            return pos;
        }
    }
}
