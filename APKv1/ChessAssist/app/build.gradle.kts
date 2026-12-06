plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.chessassist"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.chessassist"
        minSdk = 26
        targetSdk = 34
        versionCode = 1
        versionName = "0.1"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    // Used in the next steps (vision + move tracking). Declared now so the build is settled.
    implementation("org.opencv:opencv:4.9.0")
    implementation("com.github.bhlangonijr:chesslib:1.3.4")
}
