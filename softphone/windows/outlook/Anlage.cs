// Anlage.cs – Räume und Reservierungen von telrise (/client/v1/reservierung, reservierung.py). Den Zugang liest das Add-in aus den
// Einstellungen der Windows-App (../src/settings.cpp, App-Schlüssel per DPAPI). Die Reservierung ist offen wie beim Apple-Kalender:
// Die Zeit liest telrise aus dem dort verbundenen Kalender und ruft zum Beginn an.
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace Telrise.Outlook
{
    class Raum { public string Art, Nummer, Name; public bool Webinar; }
    class Raeume { public string Jitsi = ""; public List<Raum> Liste = new List<Raum>(); }
    /// <summary>Ort und Text für den Termin; der Ort kommt im Text vor, daran erkennt ihn Termin.Entfernen</summary>
    class Einladung { public string Ort, Text, Id = ""; public List<Moderator> Moderatoren = new List<Moderator>(); }
    /// <summary>Moderator eines Webinars; Ich = wer einlädt, Stand = Mail mit seinem Link (gesendet, unterwegs, fehler)</summary>
    class Moderator { public string Name = "", Mail = "", Link = "", Stand = ""; public bool Ich; }

    static class Anlage
    {
        const int Frist = 5000;                      // ms je Weg
        static Task<Raeume> abruf;
        static Raeume letzte;
        static DateTime stand;

        // Geheim: Gerätegeheimnis der Windows-App (Registry geraeteGeheimnis, DPAPI); leer bei einer älteren App
        class Zugang { public string Url, Schluessel, Geraet, Gateway, Geheim = ""; }

        static Zugang Lesen()
        {
            using (var k = Registry.CurrentUser.OpenSubKey(@"Software\Telrise Softphone"))
            {
                var geheim = k == null ? null : k.GetValue("appToken") as byte[];
                var url = k == null ? "" : ((k.GetValue("cmeWebURL") as string) ?? "").Trim().TrimEnd('/');
                if (geheim == null || url == "") throw new Hinweis("Bitte zuerst Telrise Softphone auf diesem PC einrichten.");
                if (!url.StartsWith("http", StringComparison.OrdinalIgnoreCase)) url = "https://" + url;
                // telrise prüft bei jeder Anfrage Gerätename und Geheimnis der App (X-Telrise-Geheim)
                var eigen = k.GetValue("geraeteGeheimnis") as byte[];
                var g = "";
                try { if (eigen != null) g = Encoding.UTF8.GetString(ProtectedData.Unprotect(eigen, null, DataProtectionScope.CurrentUser)); }
                catch (System.Security.Cryptography.CryptographicException) { g = ""; }
                return new Zugang
                {
                    Geheim = g,
                    Url = url, Geraet = (k.GetValue("deviceLabel") as string) ?? "", Gateway = (k.GetValue("gatewayHost") as string) ?? "",
                    Schluessel = Encoding.UTF8.GetString(ProtectedData.Unprotect(geheim, null, DataProtectionScope.CurrentUser))
                };
            }
        }

        // ---- Räume: beim Öffnen eines Termins vorab holen, damit das Menü ohne Warten aufgeht
        public static void Vorab()
        {
            if (abruf == null || abruf.IsCompleted) abruf = Task.Run(() => RaeumeHolen());
        }

        public static Raeume RaeumeFuerMenue()
        {
            if (letzte != null && DateTime.UtcNow - stand < TimeSpan.FromMinutes(1)) return letzte;
            Vorab();
            var a = abruf;
            try
            {
                if (a.Wait(Frist + 1000)) return a.Result;
            }
            catch (AggregateException e) { if (letzte == null) throw e.GetBaseException(); }
            if (letzte != null) return letzte;
            throw new Hinweis("Telrise antwortet nicht. Bitte noch einmal öffnen.");
        }

        static Raeume RaeumeHolen()
        {
            var j = Abrufen("", "GET", null);
            var r = new Raeume { Jitsi = Wert(j, "jitsi").TrimEnd('/') };
            foreach (var x in Zeilen(j, "raeume"))
                r.Liste.Add(new Raum { Art = Wert(x, "art"), Nummer = Wert(x, "nummer"), Name = Wert(x, "name"), Webinar = Wert(x, "webinar") == "True" });
            letzte = r;
            stand = DateTime.UtcNow;
            return r;
        }

        public static Einladung Reservieren(string raum, string titel)
        {
            var j = Abrufen("", "POST", new Dictionary<string, object> { { "raum", raum }, { "titel", titel } });
            var e = AusAntwort(j);
            e.Moderatoren = ModeratorenAus(j);
            if (e.Moderatoren.Count > 0) e.Id = Wert(j, "id");
            return e;
        }

        // ---- Webinar: Der Termin nennt allen den Link für Teilnehmer, Moderatoren bekommen ihren eigenen von telrise per Mail
        public static List<Moderator> ModeratorenLesen(string id)
        {
            return ModeratorenAus(Abrufen("/" + id + "/moderatoren", "GET", null));
        }

        /// <summary>Co-Moderatoren ersetzen (ohne den, der einlädt)</summary>
        public static List<Moderator> ModeratorenSetzen(string id, IEnumerable<Moderator> co)
        {
            var liste = new List<object>();
            foreach (var m in co) liste.Add(new Dictionary<string, object> { { "name", m.Name }, { "mail", m.Mail } });
            return ModeratorenAus(Abrufen("/" + id + "/moderatoren", "PUT", new Dictionary<string, object> { { "moderatoren", liste } }));
        }

        static List<Moderator> ModeratorenAus(IDictionary<string, object> j)
        {
            var aus = new List<Moderator>();
            foreach (var x in Zeilen(j, "moderatoren"))
                aus.Add(new Moderator { Name = Wert(x, "name"), Mail = Wert(x, "mail"), Link = Wert(x, "link"), Stand = Wert(x, "stand"), Ich = Wert(x, "ich") == "True" });
            return aus;
        }

        static Einladung AusAntwort(IDictionary<string, object> j)
        {
            string text = Wert(j, "text"), ort = "";
            foreach (var w in Zeilen(j, "wege"))     // der erste Weg ist der beste (Bild, Telefon, im Haus)
            {
                var url = Wert(w, "url");
                ort = url.StartsWith("sip:") || url.StartsWith("https:") ? url : url.Substring(url.IndexOf(':') + 1).Split(',')[0];
                if (Wert(w, "titel") == "Im Haus") ort = "Im Haus: " + ort;
                break;
            }
            if (text == "" || ort == "") throw new Hinweis("Der Raum hat keine Einwahl.");
            return new Einladung { Ort = ort, Text = text };
        }

        public static Einladung Jitsi()
        {
            var basis = RaeumeFuerMenue().Jitsi;
            if (basis == "") throw new Hinweis("In Telrise ist kein Jitsi-Server eingerichtet.");
            var url = basis + "/" + RaumName();
            return new Einladung { Ort = url, Text = "Jitsi-Meeting\n\nTeilnehmen: " + url + "\nGäste warten, bis der Gastgeber den Raum betritt." };
        }

        /// <summary>Gut lesbar und nicht zu erraten, wie in der Mac-App: besprechung-xxxx-xxxx-xxxx</summary>
        static string RaumName()
        {
            const string zeichen = "abcdefghjkmnpqrstuvwxyz23456789";
            var s = new StringBuilder("besprechung");
            var b = new byte[1];
            using (var zufall = RandomNumberGenerator.Create())
                for (int i = 0; i < 12; i++)
                {
                    if (i % 4 == 0) s.Append('-');
                    do zufall.GetBytes(b); while (b[0] >= 256 - 256 % zeichen.Length);      // gleich verteilt
                    s.Append(zeichen[b[0] % zeichen.Length]);
                }
            return s.ToString();
        }

        // ---- HTTP: GET Räume, POST Reservierung, GET/PUT Moderatoren. Unterwegs über den Namen des Gateways, wie die App (../src/http.cpp)
        static IDictionary<string, object> Abrufen(string mehr, string methode, object daten)
        {
            var z = Lesen();
            var pfad = "/client/v1/reservierung" + mehr + "?device=" + Uri.EscapeDataString(z.Geraet);
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            try { return Anfrage(z.Url + pfad, z, methode, daten); }
            catch (WebException e)
            {
                if (e.Response != null || z.Gateway == "") throw;
                // POST nur wiederholen, wenn der erste sicher nicht ankam
                if (methode == "POST" && (e.Status == WebExceptionStatus.Timeout || e.Status == WebExceptionStatus.ReceiveFailure)) throw;
            }
            return Anfrage("https://" + z.Gateway + pfad, z, methode, daten);
        }

        static IDictionary<string, object> Anfrage(string url, Zugang z, string methode, object daten)
        {
            var q = (HttpWebRequest)WebRequest.Create(url);
            q.Timeout = q.ReadWriteTimeout = daten == null ? Frist : 3 * Frist;     // der Server wartet bis 5 s auf seinen Mailserver
            q.AllowAutoRedirect = false;             // der Schlüssel geht nur an diese Adresse
            q.UserAgent = "Telrise Outlook";
            q.Headers["Authorization"] = "Bearer " + z.Schluessel;
            if (z.Geheim != "") q.Headers["X-Telrise-Geheim"] = z.Geheim;
            q.Method = methode;
            if (daten != null)
            {
                q.ContentType = "application/json";
                var b = Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(daten));
                using (var s = q.GetRequestStream()) s.Write(b, 0, b.Length);
            }
            HttpWebResponse a;
            try { a = (HttpWebResponse)q.GetResponse(); }
            catch (WebException e)
            {
                a = e.Response as HttpWebResponse;
                if (a == null) throw;
            }
            using (a)
            using (var s = new StreamReader(a.GetResponseStream(), Encoding.UTF8))
            {
                IDictionary<string, object> j = null;
                try { j = new JavaScriptSerializer().DeserializeObject(s.ReadToEnd()) as IDictionary<string, object>; }
                catch (ArgumentException) { }        // kein JSON, z. B. Fehlerseite eines Proxys
                if (a.StatusCode == HttpStatusCode.OK && j != null) return j;
                var text = j == null ? "" : Wert(j, "error");
                throw new Hinweis(text != "" ? text : "Telrise antwortet nicht wie erwartet (HTTP " + (int)a.StatusCode + ").");
            }
        }

        static string Wert(IDictionary<string, object> j, string name)
        {
            object v;
            return j.TryGetValue(name, out v) && v != null ? v.ToString() : "";
        }

        static IEnumerable<IDictionary<string, object>> Zeilen(IDictionary<string, object> j, string name)
        {
            object v;
            if (!j.TryGetValue(name, out v) || !(v is IEnumerable)) yield break;
            foreach (var x in (IEnumerable)v)
                if (x is IDictionary<string, object>) yield return (IDictionary<string, object>)x;
        }

        public static string Text(Exception e)
        {
            if (e is Hinweis) return e.Message;
            if (e is WebException) return "Keine Verbindung zu Telrise.";
            if (e is CryptographicException) return "Der App-Schlüssel ist nicht lesbar. Bitte in Telrise Softphone neu speichern.";
            return "Das hat nicht geklappt: " + e.Message;
        }
    }
}
