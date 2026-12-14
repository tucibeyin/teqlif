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

// AGP 9.x: proguard-android.txt kaldırıldı; eski paketlerdeki referansları
// proguard-android-optimize.txt ile override eder (flutter_inappwebview_android vb.)
subprojects {
    afterEvaluate {
        extensions.findByType<com.android.build.gradle.BaseExtension>()?.apply {
            buildTypes.all {
                proguardFiles.replaceAll { f ->
                    if (f.name == "proguard-android.txt") {
                        defaultProguardFile("proguard-android-optimize.txt")
                    } else f
                }
            }
        }
    }
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}