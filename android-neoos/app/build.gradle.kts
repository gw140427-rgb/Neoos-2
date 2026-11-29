tasks.register<Exec>("assembleDebug") {
    workingDir = file("../heliboard")
    commandLine("bash", "-c", "chmod +x gradlew && ./gradlew assembleDebug --no-daemon")
    doLast {
        val outDir = file("build/outputs/apk/debug")
        outDir.mkdirs()
        val apk = fileTree("../heliboard/app/build/outputs/apk/debug") {
            include("*.apk")
        }.first()
        apk.copyTo(file("build/outputs/apk/debug/app-debug.apk"), overwrite = true)
    }
}
