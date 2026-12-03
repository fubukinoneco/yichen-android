plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

val yichenAbi = providers.gradleProperty("yichenAbi").orElse("arm64-v8a").get()
require(yichenAbi in setOf("arm64-v8a", "x86_64")) { "Unsupported Android build ABI" }
val wheelAbi = yichenAbi.replace('-', '_')
val yichenTestRunner = providers.gradleProperty("yichenTestRunner").orElse("harness").get()
require(yichenTestRunner in setOf("harness", "ui", "live", "business", "registered", "components", "channels", "maintenance", "maintenance_registered")) { "Unsupported test runner" }

android {
    namespace = "com.yichen.android"
    compileSdk = 35
    buildToolsVersion = "36.0.0"
    defaultConfig {
        applicationId = "com.yichen.android"
        minSdk = 34
        targetSdk = 35
        versionCode = 86
        versionName = "0.2.3"
        testInstrumentationRunner = when (yichenTestRunner) {
            "maintenance_registered" -> "com.yichen.android.MaintenanceRegisteredInstrumentation"
            "maintenance" -> "com.yichen.android.MaintenanceInstrumentation"
            "channels" -> "com.yichen.android.ChannelSettingsInstrumentation"
            "ui" -> "com.yichen.android.UiShellInstrumentation"
            "live" -> "com.yichen.android.LiveChannelInstrumentation"
            "business" -> "com.yichen.android.BusinessChainsInstrumentation"
            "registered" -> "com.yichen.android.RegisteredInstallInstrumentation"
            "components" -> "com.yichen.android.ComponentMigrationInstrumentation"
            else -> "com.yichen.android.HarnessSmokeInstrumentation"
        }
        ndk { abiFilters += yichenAbi }
    }
    buildTypes {
        getByName("release") { isDebuggable = false }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    packaging { jniLibs.useLegacyPackaging = true }
    androidResources { noCompress += listOf("onnx", "fst", "py", "pyc", "wav") }
}

// Signed runtime resources are read directly from the APK by isolated processes.
// No application sources, requirements, credentials or private files enter this tree.
for (variant in listOf("debug", "release")) {
    val title = variant.replaceFirstChar { it.uppercaseChar() }
    val publicCaWheel = rootProject.file("wheels/certifi-2026.10.19-py3-none-any.whl")
    // Chaquopy's stdlib trust file is independent of its installed certifi package.
    afterEvaluate {
        tasks.named("generate${title}PythonMiscAssets").configure {
            inputs.file(publicCaWheel)
            doLast {
                project.copy {
                    from(zipTree(publicCaWheel)) {
                        include("certifi/cacert.pem")
                        eachFile { path = "cacert.pem" }
                        includeEmptyDirs = false
                    }
                    into(layout.buildDirectory.dir("python/assets/misc/$variant/chaquopy"))
                }
            }
        }
    }
    val generated = "generated/sequenceIsolation/$variant/$yichenAbi"
    val isolatedAssets = tasks.register<Sync>("prepare${title}SequencePython") {
        dependsOn("generate${title}PythonMiscAssets")
        into(layout.buildDirectory.dir("$generated/assets/sequence_isolation/python"))
        for (archive in listOf("stdlib-common.imy", "bootstrap.imy")) {
            from(provider { zipTree(layout.buildDirectory.file("python/assets/misc/$variant/chaquopy/$archive").get().asFile) }) {
                include("**/*.py", "**/*.pyc")
            }
        }
        from("src/main/assets/sequence_isolation") { include("*.py") }
        duplicatesStrategy = DuplicatesStrategy.FAIL
    }
    val isolatedNatives = tasks.register<Sync>("prepare${title}SequenceNatives") {
        dependsOn("generate${title}PythonMiscAssets")
        into(layout.buildDirectory.dir("$generated/jniLibs/$yichenAbi"))
        from(layout.buildDirectory.dir("python/assets/misc/$variant/chaquopy/bootstrap-native/$yichenAbi")) {
            include("**/*.so")
            eachFile {
                val module = if (relativePath.pathString == "java/chaquopy.so") "java_chaquopy"
                    else name.substringBefore(".cpython-")
                require(module in setOf("_bz2", "_ctypes", "_datetime", "_lzma", "_opcode", "_random",
                    "_struct", "binascii", "math", "mmap", "zlib", "java_chaquopy"))
                path = "libsequence_py_$module.so"
            }
            includeEmptyDirs = false
        }
    }
    android.sourceSets.getByName(variant) {
        assets.srcDir(files(layout.buildDirectory.dir("$generated/assets")).builtBy(isolatedAssets))
        jniLibs.srcDir(files(layout.buildDirectory.dir("$generated/jniLibs")).builtBy(isolatedNatives))
    }
    tasks.matching { it.name == "merge${title}Assets" }.configureEach { dependsOn(isolatedAssets) }
    tasks.matching { it.name == "merge${title}JniLibFolders" }.configureEach { dependsOn(isolatedNatives) }
    // AGP's lint source model resolves source directories without their builtBy metadata.
    tasks.matching { it.name in setOf("generate${title}LintVitalReportModel", "generate${title}LintReportModel",
        "lintVitalAnalyze$title", "lintAnalyze$title") }.configureEach {
        dependsOn(isolatedAssets, isolatedNatives)
    }
}

dependencies {
    implementation("androidx.webkit:webkit:1.17.1")
    implementation(files(rootProject.file("third_party/sherpa-onnx/1.13.4/sherpa-onnx-1.13.4.aar")))
}

chaquopy {
    defaultConfig {
        version = "3.13"
        buildPython(System.getenv("YICHEN_BUILD_PYTHON") ?: "python")
        pip {
            options("--no-index", "--find-links", rootProject.file("wheels").absolutePath)
            install("-r", rootProject.file("requirements-android.txt").absolutePath)
            install(rootProject.file("wheels/pydantic_core-2.41.5-1-cp313-cp313-android_34_${wheelAbi}.whl").absolutePath)
            install(rootProject.file("wheels/rpds_py-0.28.0-1-cp313-cp313-android_34_${wheelAbi}.whl").absolutePath)
            install(rootProject.file("wheels/chaquopy_freetype-2.9.1-3-py3-none-android_34_${wheelAbi}.whl").absolutePath)
            if (yichenAbi == "x86_64") {
                install(rootProject.file("wheels/chaquopy_libjpeg-1.5.3-2-py3-none-android_34_x86_64.whl").absolutePath)
            }
        }
        extractPackages("core")
        extractPackages("mobile_sequence_assets")
        extractPackages("mobile_official_skills")
        extractPackages("mobile_component_assets")
        extractPackages("mobile_data_chart_assets")
        pyc { src = false }
    }
    sourceSets {
        getByName("main") {
            srcDir(rootProject.file("runtime"))
            srcDir(rootProject.file("vendor"))
            srcDir(rootProject.file("upstream_workbench"))
            srcDir(rootProject.file("third_party/mcp-python-sdk/1.30.0"))
        }
    }
}
