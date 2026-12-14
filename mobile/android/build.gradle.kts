allprojects {
    repositories {
        google()
        mavenCentral()
    }
}

val newBuildDir: Directory =
    rootProject.layout.buildDirectory
        .dir("../../build")
        .get()
rootProject.layout.buildDirectory.value(newBuildDir)

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}

subprojects {
    project.evaluationDependsOn(":app")
}

// AGP 9.x: eski plugin paketleri compileSdk'yı hardcode ediyor (örn. 34).
// flutter_plugin_android_lifecycle compileSdk 36 gerektirdiğinden tüm
// kütüphane subproject'lerine minimum 36 uygulanır.
// pluginManager.withPlugin: afterEvaluate'ten farklı olarak evaluation
// sırasından bağımsız çalışır, "already evaluated" hatasını önler.
subprojects {
    pluginManager.withPlugin("com.android.library") {
        extensions.configure<com.android.build.api.dsl.LibraryExtension> {
            if (compileSdk == null || compileSdk!! < 36) compileSdk = 36
        }
    }
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}