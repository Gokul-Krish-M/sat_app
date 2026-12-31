import java.util.Properties

plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// Release signing key: android/key.properties (never commit it or the .jks file).
// Without it, release builds stop: the debug key is different on every computer, so phones
// would refuse the APK as an update ("package conflicts with an existing package").
// To test a release build without the key: flutter build apk --release -P allowDebugSigning=true
val keyProperties = Properties().apply {
    val f = rootProject.file("key.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}

val allowDebugSigning = findProperty("allowDebugSigning")?.toString().toBoolean()

gradle.taskGraph.whenReady {
    val buildsRelease = allTasks.any {
        it.project == project && Regex("(assemble|package|bundle|sign).*Release(Bundle)?").matches(it.name)
    }
    if (buildsRelease && keyProperties.isEmpty && !allowDebugSigning) {
        throw GradleException(
            "Release signing key missing: create mobile/android/key.properties " +
                "(see \"Release signing\" in README.md). For a test-only build that must not be " +
                "handed out, add: -P allowDebugSigning=true",
        )
    }
}

android {
    namespace = "com.sat.attendance"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        // Was com.sat.attendance until 1.0.0. Those APKs were signed with a debug key, so phones
        // refused properly signed ones ("package conflicts with an existing package").
        // Never change it again: phones treat a new ID as a different app.
        applicationId = "com.sriammantech.clockin"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        // The number after "+" in pubspec.yaml, the same for every APK type
        // (force-version-code-ignoring-abi in gradle.properties).
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    signingConfigs {
        if (keyProperties.isNotEmpty()) {
            create("release") {
                keyAlias = keyProperties["keyAlias"] as String
                keyPassword = keyProperties["keyPassword"] as String
                storeFile = file(keyProperties["storeFile"] as String)
                storePassword = keyProperties["storePassword"] as String
            }
        }
    }

    buildTypes {
        release {
            signingConfig = if (keyProperties.isNotEmpty()) signingConfigs.getByName("release")
                            else signingConfigs.getByName("debug")
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}
