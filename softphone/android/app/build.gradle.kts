import java.util.Properties

plugins {
    id("com.android.application")
    id("com.google.gms.google-services")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Build-Nummer wie bei iOS/Mac/Windows: Anzahl der Commits im Repo (Fallback 1).
val gitCommits: Int = try {
    val p = ProcessBuilder("git", "rev-list", "--count", "HEAD")
        .directory(rootDir).redirectErrorStream(true).start()
    p.inputStream.bufferedReader().readText().trim().toInt()
} catch (e: Exception) { 1 }

// Versionsnummer aus VERSION im Hauptordner, Paketname aus lokal.properties (nicht eingecheckt, Schlüssel
// telrise.applicationId; muss zu google-services.json passen), sonst der Platzhalter.
val telriseVersion: String = rootDir.resolve("../../VERSION").takeIf { it.exists() }?.readText()?.trim() ?: "1.0.0"
val lokal = Properties().apply {
    rootDir.resolve("lokal.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) }
}
val telriseAppId: String = lokal.getProperty("telrise.applicationId") ?: "org.telrise.softphone"

// Android Auto mit eigener Oberfläche und Anrufen (src/auto): ./gradlew assembleRelease -Pauto=1
// Google nimmt solche Builds bisher nur in internen und geschlossenen Tests an und lehnt sie in offenen Tests und im
// Play Store ab, deshalb ohne den Schalter nicht enthalten. Chat-Mitteilungen im Auto gehen immer.
val auto = providers.gradleProperty("auto").orNull == "1"

android {
    namespace = "org.telrise.softphone"
    compileSdk = 36
    ndkVersion = "27.2.12479018"

    defaultConfig {
        applicationId = telriseAppId
        minSdk = 26
        targetSdk = 36
        versionCode = gitCommits
        versionName = "$telriseVersion ($gitCommits)"

        // Die SIP-Schicht ist für arm64 gebaut (third_party/build-android.sh); x86_64 folgt für den Emulator.
        ndk {
            abiFilters += listOf("arm64-v8a")
        }
    }

    // Upload-Schlüssel für Google Play (Play App Signing): liegt außerhalb des Repos, Ordner aus
    // lokal.properties (telrise.uploadDir, Standard ~/.telrise-android) mit upload.jks und upload.passwort.
    val uploadDir = File(lokal.getProperty("telrise.uploadDir") ?: (System.getProperty("user.home") + "/.telrise-android"))
    val uploadJks = uploadDir.resolve("upload.jks")
    if (uploadJks.exists()) {
        val pw = uploadDir.resolve("upload.passwort").readText().trim()
        signingConfigs {
            create("upload") {
                storeFile = uploadJks
                storePassword = pw
                keyAlias = "upload"
                keyPassword = pw
            }
        }
    }

    sourceSets {
        getByName("main").kotlin.directories.add(if (auto) "src/auto/java" else "src/ohneauto/java")
        if (auto) for (typ in listOf("debug", "release")) getByName(typ).apply {
            manifest.srcFile("src/auto/AndroidManifest.xml")
            res.directories.add("src/auto/res")
        }
    }

    buildTypes {
        release {
            // R8: verkleinert vor allem die Material-Icons (ohne: 20 MB AAB)
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            // keine Symbole im Bundle (sonst über 10 MB für den Upload im Browser)
            ndk { debugSymbolLevel = "NONE" }
            if (uploadJks.exists()) signingConfig = signingConfigs.getByName("upload")
        }
    }

    externalNativeBuild {
        cmake {
            path = file("src/main/cpp/CMakeLists.txt")
            version = "3.22.1"
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true   // Build-Nummer in der Oberfläche
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation(platform("com.google.firebase:firebase-bom:35.2.0"))
    implementation("com.google.firebase:firebase-messaging")
    // QR-Code der Einrichtung (telrise): Scanner der Play-Dienste, braucht keine Kamera-Berechtigung
    implementation("com.google.android.gms:play-services-code-scanner:16.1.0")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    // Oberfläche: Jetpack Compose mit Material 3
    implementation(platform("androidx.compose:compose-bom:2025.06.00"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.activity:activity-compose:1.10.1")
    if (auto) {
        implementation("androidx.car.app:app:1.7.0")
        implementation("androidx.core:core-telecom:1.0.1")
    }
    debugImplementation("androidx.compose.ui:ui-tooling")
}
