// Addin.cs – Outlook-Add-in „Telrise-Konferenz“, das Gegenstück zum Plugin im Apple-Kalender (../../TelriseMacJitsi):
// Im Termin steht im Menüband der Knopf „Konferenz“ mit den freigegebenen Räumen der Audio- und Videobrücke und „Jitsi-Meeting“.
// COM-Add-in für das klassische Outlook, nur mit .NET Framework (in Windows enthalten); die Office-Schnittstellen stehen unten.
// C# 5: gebaut wird mit dem csc.exe aus Windows (build.ps1).
using System;
using System.Drawing;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyVersion("1.0.0.0")]      // steht in der Registry (build.ps1), nie ändern; die Build-Nummer trägt die Dateiversion
[assembly: ComVisible(false)]
[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.7.2")]

namespace Telrise.Outlook
{
    [ComVisible(true), Guid("7D0F5B62-93C4-4E1B-A5D8-1C6E2F84B937"), ProgId("Telrise.Outlook"), ClassInterface(ClassInterfaceType.AutoDispatch)]
    public class Addin : IDTExtensibility2, IRibbonExtensibility
    {
        const string NS = "http://schemas.microsoft.com/office/2009/07/customui";

        public void OnConnection(object application, int modus, object addIn, ref Array custom) { }
        public void OnDisconnection(int modus, ref Array custom) { }
        public void OnAddInsUpdate(ref Array custom) { }
        public void OnStartupComplete(ref Array custom) { }
        public void OnBeginShutdown(ref Array custom) { }

        public string GetCustomUI(string ribbon)
        {
            if (ribbon != "Microsoft.Outlook.Appointment") return "";
            Anlage.Vorab();
            return "<customUI xmlns='" + NS + "'><ribbon><tabs><tab idMso='TabAppointment'><group id='telrise' label='Telrise'>"
                + "<dynamicMenu id='telriseKonferenz' label='Konferenz' size='large' getImage='Symbol' getContent='Menue' invalidateContentOnDrop='true'"
                + " screentip='Konferenz hinzufügen' supertip='Fügt dem Termin einen Konferenzraum der Telefonanlage oder ein Jitsi-Meeting hinzu.'/>"
                + "</group></tab></tabs></ribbon></customUI>";
        }

        public object Symbol(object control)
        {
            using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("telrise.ico"))
            using (var i = new Icon(s, 32, 32))
                return Bild.Von(i.ToBitmap());
        }

        public string Menue(object control)
        {
            var s = new StringBuilder("<menu xmlns='" + NS + "'>");
            try
            {
                var r = Anlage.RaeumeFuerMenue();
                foreach (var raum in r.Liste)
                    s.Append(Knopf("raum" + raum.Nummer, "raum:" + raum.Nummer,
                        raum.Name + (raum.Webinar ? " (Webinar)" : raum.Art == "video" ? " (Videokonferenz)" : " (Telefonkonferenz)"), true));
                if (r.Jitsi != "") s.Append(Knopf("jitsi", "jitsi", "Jitsi-Meeting", true));
                if (r.Liste.Count == 0 && r.Jitsi == "") s.Append(Knopf("leer", "", "In Telrise ist kein Raum freigegeben.", false));
            }
            catch (Exception e) { s.Append(Knopf("fehler", "", Anlage.Text(e), false)); }
            s.Append("<menuSeparator id='strich'/>").Append(Knopf("moderatoren", "moderatoren", "Moderatoren des Webinars …", true)).Append(Knopf("weg", "weg", "Konferenz entfernen", true)).Append("</menu>");
            return s.ToString();
        }

        static string Knopf(string id, string tag, string label, bool an)
        {
            // & im Namen ist im Menüband die Zugriffstaste, && ein Zeichen
            return "<button id='" + SecurityElement.Escape(id) + "' tag='" + SecurityElement.Escape(tag) + "' label='"
                + SecurityElement.Escape(label.Replace("&", "&&")) + "' onAction='Waehlen'" + (an ? "" : " enabled='false'") + "/>";
        }

        public void Waehlen(object control)
        {
            var vorher = Cursor.Current;
            try
            {
                Cursor.Current = Cursors.WaitCursor;
                dynamic c = control;
                string tag = c.Tag;
                object fenster = c.Context;
                if (tag == "weg")
                {
                    if (!Termin.Entfernen(fenster)) throw new Hinweis("In diesem Termin steht keine Konferenz von Telrise.");
                }
                else if (tag == "moderatoren")
                {
                    var id = Termin.Kennung(fenster);
                    if (id == "") throw new Hinweis("In diesem Termin steht kein Webinar von Telrise.");
                    Moderatoren.Zeigen(id, Anlage.ModeratorenLesen(id), Termin.Eingeladene(fenster));
                }
                else
                {
                    var e = tag == "jitsi" ? Anlage.Jitsi() : Anlage.Reservieren(tag.Substring("raum:".Length), Termin.Betreff(fenster));
                    Termin.Einsetzen(fenster, e);
                    if (e.Id != "") Moderatoren.Zeigen(e.Id, e.Moderatoren, Termin.Eingeladene(fenster));
                }
            }
            catch (Exception e)
            {
                Cursor.Current = vorher;
                MessageBox.Show(Anlage.Text(e), "Telrise", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            finally { Cursor.Current = vorher; }
        }
    }

    /// <summary>Meldung, die der Benutzer so sehen soll</summary>
    class Hinweis : Exception { public Hinweis(string text) : base(text) { } }

    class Bild : AxHost
    {
        Bild() : base("") { }
        public static object Von(Image bild) { return GetIPictureDispFromPicture(bild); }
    }

    [ComImport, Guid("B65AD801-ABAF-11D0-BB8B-00A0C90F2744"), InterfaceType(ComInterfaceType.InterfaceIsDual)]
    public interface IDTExtensibility2
    {
        [DispId(1)] void OnConnection([MarshalAs(UnmanagedType.IDispatch)] object application, int modus, [MarshalAs(UnmanagedType.IDispatch)] object addIn,
            [MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
        [DispId(2)] void OnDisconnection(int modus, [MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
        [DispId(3)] void OnAddInsUpdate([MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
        [DispId(4)] void OnStartupComplete([MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
        [DispId(5)] void OnBeginShutdown([MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_VARIANT)] ref Array custom);
    }

    [ComImport, Guid("000C0396-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsDual)]
    public interface IRibbonExtensibility
    {
        [DispId(1)] [return: MarshalAs(UnmanagedType.BStr)] string GetCustomUI([MarshalAs(UnmanagedType.BStr)] string ribbon);
    }
}
