import AppKit

// Use the per-profile Electron lock to distinguish instances with the same bundle ID.
func runningClient(in directory: URL) -> NSRunningApplication? {
    let lock = directory.appendingPathComponent("SingletonLock")
    guard let target = try? FileManager.default.destinationOfSymbolicLink(atPath: lock.path),
          let suffix = target.split(separator: "-").last,
          let pid = pid_t(suffix), pid > 0,
          let app = NSRunningApplication(processIdentifier: pid),
          app.bundleIdentifier == "com.openai.codex", !app.isTerminated else {
        return nil
    }
    return app
}

guard CommandLine.arguments.count == 3 else { exit(2) }
let home = CommandLine.arguments[1]
let directory = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)

if let app = runningClient(in: directory) {
    if app.isActive { exit(0) }
    app.activate(options: [.activateAllWindows])
    let deadline = Date().addingTimeInterval(1.5)
    repeat {
        if NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier { exit(0) }
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
    } while Date() < deadline
    exit(3)
}

guard let bundle = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.openai.codex") else {
    exit(4)
}
let configuration = NSWorkspace.OpenConfiguration()
configuration.createsNewApplicationInstance = true
configuration.activates = true
configuration.environment = [
    "CODEX_HOME": home,
    "CODEX_ELECTRON_USER_DATA_PATH": directory.path
]
configuration.arguments = ["--user-data-dir=\(directory.path)"]
NSWorkspace.shared.openApplication(at: bundle, configuration: configuration) { app, error in
    guard let app = app, error == nil else { exit(5) }
    // During cold startup the app registers with Launch Services before creating its lock.
    let deadline = Date().addingTimeInterval(6)
    repeat {
        if runningClient(in: directory)?.processIdentifier == app.processIdentifier {
            exit(0)
        }
        RunLoop.current.run(until: Date().addingTimeInterval(0.1))
    } while Date() < deadline && !app.isTerminated
    exit(6)
}
RunLoop.main.run()
