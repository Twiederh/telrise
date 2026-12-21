# Die SIP-Schicht (telrisesip_jni.c) ruft onEvent der Listener-Implementierung per JNI auf.
-keep class org.telrise.softphone.sip.TelriseSipNative { *; }
-keep interface org.telrise.softphone.sip.TelriseSipNative$Listener { *; }
-keep class * implements org.telrise.softphone.sip.TelriseSipNative$Listener {
    public void onEvent(int, java.lang.String, java.lang.String, java.lang.String);
    public void onCamera(boolean, java.lang.String);
    public void onVideoSize(boolean, int, int);
}
