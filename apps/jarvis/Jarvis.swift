// Jarvis: menu bar switch and panel for the always-on web board (2026-12-16). All work is done by ~/.claude/bin/jarvis.
// Original ring artwork, drawn in code. Build: ~/.claude/jarvis/build.sh
// Extra modes for the build and checks: --icon <png> (app icon), --render <on|off> <png> (the panel), --bar <png>.
import Cocoa
import SwiftUI

let cli = NSString(string: "~/.claude/bin/jarvis").expandingTildeInPath
let cyan = Color(red: 0.36, green: 0.88, blue: 1.0)
let amber = Color(red: 1.0, green: 0.72, blue: 0.28)
let coral = Color(red: 1.0, green: 0.42, blue: 0.42)
let mint = Color(red: 0.36, green: 0.95, blue: 0.72)

func run(_ arg: String) -> (Int32, String) {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: cli)
    p.arguments = [arg]
    let pipe = Pipe()
    p.standardOutput = pipe
    p.standardError = pipe
    do { try p.run() } catch { return (1, "\(error)") }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    return (p.terminationStatus, (String(data: data, encoding: .utf8) ?? "").trimmingCharacters(in: .whitespacesAndNewlines))
}

struct Info: Decodable {
    var state = "off", waiting = 0, working = 0, silent = 0, done = 0, next = ""
}

final class Model: ObservableObject {
    @Published var info = Info()
    @Published var busy = false
    @Published var error = ""
    var changed: () -> Void = {}

    func refresh() {
        if busy { return }
        DispatchQueue.global().async {
            let d = try? JSONDecoder().decode(Info.self, from: Data(run("info").1.utf8))
            DispatchQueue.main.async { if let d, !self.busy { self.info = d; self.changed() } }
        }
    }

    func act(_ arg: String, then: @escaping () -> Void = {}) {
        if busy { return }
        busy = true; error = ""
        DispatchQueue.global().async {
            let (code, text) = run(arg)
            DispatchQueue.main.async {
                self.busy = false
                self.error = code == 0 ? "" : text
                self.refresh()
                if code == 0 { then() }
            }
        }
    }
}

/// Concentric rings around a lit core; `t` is seconds, so the panel can turn them.
struct Reactor: View {
    var t: Double
    var lit: Bool
    var body: some View {
        Canvas { g, size in
            let c = CGPoint(x: size.width / 2, y: size.height / 2), r = min(size.width, size.height) / 2
            let tone = lit ? cyan : Color(white: 0.5)
            func arcs(_ radius: Double, _ width: Double, _ n: Int, _ fill: Double, _ speed: Double, _ alpha: Double) {
                for i in 0..<n {
                    let a = (Double(i) / Double(n)) * 360 + t * speed
                    var p = Path()
                    p.addArc(center: c, radius: r * radius, startAngle: .degrees(a), endAngle: .degrees(a + 360 / Double(n) * fill), clockwise: false)
                    g.stroke(p, with: .color(tone.opacity(alpha)), style: .init(lineWidth: r * width, lineCap: .butt))
                }
            }
            if lit {
                g.fill(Path(ellipseIn: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r)),
                       with: .radialGradient(.init(colors: [cyan.opacity(0.42), cyan.opacity(0)]), center: c, startRadius: 0, endRadius: r))
            }
            arcs(0.92, 0.02, 60, 0.35, 4, lit ? 0.55 : 0.35)
            arcs(0.78, 0.05, 3, 0.78, -14, 0.95)
            arcs(0.62, 0.11, 10, 0.72, 9, lit ? 0.7 : 0.4)
            arcs(0.44, 0.03, 1, 1, 0, 0.9)
            let pulse = lit ? 0.27 + 0.015 * sin(t * 2.4) : 0.2
            let core = Path(ellipseIn: CGRect(x: c.x - r * pulse, y: c.y - r * pulse, width: 2 * r * pulse, height: 2 * r * pulse))
            g.fill(core, with: lit ? .radialGradient(.init(colors: [.white, cyan]), center: c, startRadius: 0, endRadius: r * pulse) : .color(tone.opacity(0.5)))
        }
    }
}

struct Panel: View {
    @ObservedObject var m: Model
    var still = false
    var open: () -> Void = {}
    var quit: () -> Void = {}
    @Environment(\.accessibilityReduceMotion) var calm
    var lit: Bool { m.info.state == "on" }

    func stat(_ n: Int, _ label: String, _ color: Color) -> some View {
        VStack(spacing: 2) {
            Text("\(n)").font(.system(size: 20, weight: .medium, design: .monospaced)).foregroundStyle(n > 0 ? color : Color(white: 0.5))
            Text(label).font(.system(size: 10)).foregroundStyle(Color(white: 0.68))
        }.frame(maxWidth: .infinity)
    }

    var headline: String {
        if m.busy { return "Зачекай…" }
        switch m.info.state {
        case "on": return m.info.waiting > 0 ? "Чекає на тебе: \(m.info.waiting)" : "Усе спокійно"
        case "error": return "Не відповідає"
        default: return "Вимкнено"
        }
    }

    var body: some View {
        VStack(spacing: 16) {
            HStack {
                Text("ДЖАРВІС").font(.system(size: 12, weight: .semibold, design: .monospaced)).tracking(4)
                Spacer()
                Toggle("", isOn: Binding(get: { m.info.state != "off" }, set: { m.act($0 ? "on" : "off") }))
                    .toggleStyle(.switch).labelsHidden().tint(cyan).disabled(m.busy)
                    .accessibilityLabel("Дошка увімкнена")
            }
            Group {
                if still || calm || !lit { Reactor(t: 3, lit: lit) } else {
                    TimelineView(.animation(minimumInterval: 1 / 30)) { x in
                        Reactor(t: x.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 3600), lit: true)
                    }
                }
            }.frame(width: 148, height: 148)
            VStack(spacing: 4) {
                Text(headline).font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(m.info.state == "error" ? coral : lit && m.info.waiting > 0 ? amber : .white)
                Text(m.error.isEmpty ? (lit && !m.info.next.isEmpty ? m.info.next : "localhost:4747") : m.error)
                    .font(.system(size: 12)).foregroundStyle(m.error.isEmpty ? Color(white: 0.72) : coral)
                    .multilineTextAlignment(.center).lineLimit(3).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                stat(m.info.waiting, "чекає", amber)
                stat(m.info.working, "працює", cyan)
                stat(m.info.silent, "мовчить", coral)
                stat(m.info.done, "готово", mint)
            }
            Button(action: { m.act("open", then: open) }) {
                Text(lit ? "Відкрити дошку" : "Увімкнути й відкрити").font(.system(size: 13, weight: .semibold))
                    .frame(maxWidth: .infinity).frame(height: 36)
                    .background(cyan, in: RoundedRectangle(cornerRadius: 8)).foregroundStyle(Color(red: 0.02, green: 0.1, blue: 0.14))
            }.buttonStyle(.plain).disabled(m.busy)
        }
        .padding(20).frame(width: 300).foregroundStyle(.white)
        .background(Color(red: 0.027, green: 0.055, blue: 0.086))
        .environment(\.colorScheme, .dark)
    }
}

/// Template glyph, so macOS tints it for light and dark menu bars.
func barIcon(_ on: Bool, side: CGFloat = 18) -> NSImage {
    let img = NSImage(size: NSSize(width: side, height: side), flipped: false) { _ in
        let c = NSPoint(x: side / 2, y: side / 2), u = side / 18
        NSColor.black.setStroke(); NSColor.black.setFill()
        for i in 0..<3 {
            let p = NSBezierPath()
            let a = CGFloat(i) * 120 + 100
            p.appendArc(withCenter: c, radius: 7.4 * u, startAngle: a, endAngle: a + 92)
            p.lineWidth = 1.5 * u; p.stroke()
        }
        let ring = NSBezierPath(ovalIn: NSRect(x: c.x - 4.3 * u, y: c.y - 4.3 * u, width: 8.6 * u, height: 8.6 * u))
        ring.lineWidth = 1.1 * u; ring.stroke()
        if on { NSBezierPath(ovalIn: NSRect(x: c.x - 2.2 * u, y: c.y - 2.2 * u, width: 4.4 * u, height: 4.4 * u)).fill() }
        return true
    }
    img.isTemplate = true
    return img
}

/// Borderless window that always takes the panel's own size (a popover adds safe-area insets and cut the last button).
final class Sheet: NSPanel {
    var top = NSPoint.zero  // top centre, kept while the content grows or shrinks
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { orderOut(nil) }

    convenience init(_ view: Panel) {
        self.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        let host = NSHostingController(rootView: view.clipShape(RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(cyan.opacity(0.22))))
        host.sizingOptions = [.preferredContentSize]
        host.safeAreaRegions = []
        contentViewController = host
        isOpaque = false; backgroundColor = .clear; hasShadow = true
        level = .popUpMenu; isReleasedWhenClosed = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
    }

    func place(_ anchor: NSPoint, _ screen: NSRect) {
        contentView?.layoutSubtreeIfNeeded()
        let size = contentViewController?.view.fittingSize ?? frame.size
        let x = min(max(anchor.x - size.width / 2, screen.minX + 8), screen.maxX - size.width - 8)
        setFrame(NSRect(x: x, y: anchor.y - size.height, width: size.width, height: size.height), display: true)
        top = anchor
    }
}

final class App: NSObject, NSApplicationDelegate, NSWindowDelegate {
    var item: NSStatusItem!
    var sheet: Sheet!
    var closedAt = Date.distantPast
    let model = Model()

    func applicationDidFinishLaunching(_ n: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.autosaveName = "local.claude.jarvis"
        item.button?.target = self
        item.button?.action = #selector(toggle)
        item.button?.imagePosition = .imageLeading
        sheet = Sheet(Panel(m: model, open: { [weak self] in self?.sheet.orderOut(nil) }))
        sheet.delegate = self
        model.changed = { [weak self] in self?.draw() }
        draw(); model.refresh()
        Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in self?.model.refresh() }
    }

    func draw() {
        let i = model.info
        item.button?.image = barIcon(i.state == "on")
        item.button?.title = i.state == "on" && i.waiting > 0 ? " Джарвіс \(i.waiting)" : " Джарвіс"
        item.button?.toolTip = i.state == "on" ? "Джарвіс увімкнено, чекає на тебе: \(i.waiting)" : i.state == "error" ? "Джарвіс не відповідає" : "Джарвіс вимкнено"
    }

    @objc func toggle() {
        guard let b = item.button else { return }
        if sheet.isVisible { sheet.orderOut(nil); return }
        if Date().timeIntervalSince(closedAt) < 0.3 { return }  // this very click has just closed it
        model.refresh()
        guard let w = b.window, let screen = w.screen ?? NSScreen.main else { return }
        let r = w.convertToScreen(b.convert(b.bounds, to: nil))
        sheet.place(NSPoint(x: r.midX, y: r.minY - 6), screen.frame)
        sheet.makeKeyAndOrderFront(nil)
    }

    func windowDidResignKey(_ n: Notification) { closedAt = Date(); sheet.orderOut(nil) }
    func windowDidResize(_ n: Notification) {  // a longer question or an error: grow downwards, stay under the icon
        guard sheet.isVisible else { return }
        if abs(sheet.frame.maxY - sheet.top.y) > 0.5 { sheet.setFrameTopLeftPoint(NSPoint(x: sheet.frame.minX, y: sheet.top.y)) }
    }
}

@MainActor func save<V: View>(_ v: V, _ path: String, scale: CGFloat) {
    let r = ImageRenderer(content: v); r.scale = scale
    let rep = NSBitmapImageRep(cgImage: r.cgImage!)
    try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: path))
}

let args = CommandLine.arguments
let app = NSApplication.shared
if args.count == 3, args[1] == "--icon" {
    MainActor.assumeIsolated { save(Reactor(t: 3, lit: true).padding(120).frame(width: 824, height: 824)
        .background(Color(red: 0.027, green: 0.055, blue: 0.086), in: RoundedRectangle(cornerRadius: 185))
        .frame(width: 1024, height: 1024), args[2], scale: 1) }
} else if args.count == 4, args[1] == "--render" {
    let m = Model()
    m.info = args[2] == "on" ? Info(state: "on", waiting: 2, working: 1, silent: 1, done: 1, next: "Комісію рахувати як maker чи taker?") : Info()
    MainActor.assumeIsolated { save(Panel(m: m, still: true), args[3], scale: 2) }
} else if args.count == 3, args[1] == "--bar" {
    MainActor.assumeIsolated { save(HStack(spacing: 24) { Image(nsImage: barIcon(true)); Text("Джарвіс 2"); Image(nsImage: barIcon(false)); Text("Джарвіс") }
        .padding(8).background(.white).foregroundStyle(.black), args[2], scale: 6) }
} else if args.count == 4, args[1] == "--window" {  // the real window with a short or long question, captured off screen
    MainActor.assumeIsolated {
        let m = Model()
        m.info = Info(state: "on", waiting: 2, working: 0, silent: 2, done: 1, next: args[2] == "long"
            ? "Дуже довге питання до власника, яке займає кілька рядків і має повністю вміститись у вікні, не обрізавши кнопку внизу?" : "Комісію рахувати як maker чи taker?")
        let w = Sheet(Panel(m: m, still: true))
        w.place(NSPoint(x: -2000, y: -200), NSRect(x: -4000, y: -2000, width: 4000, height: 2000))
        w.orderFront(nil)
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        let v = w.contentView!
        let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds)!
        v.cacheDisplay(in: v.bounds, to: rep)
        try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: args[3]))
        print("window", w.frame.size, "content needs", w.contentViewController!.view.fittingSize, "insets", v.safeAreaInsets)
    }
} else if args.count > 1 {
    fputs("unknown arguments\n", stderr); exit(2)
} else if NSRunningApplication.runningApplications(withBundleIdentifier: "local.claude.jarvis").contains(where: { $0.processIdentifier != getpid() }) {
    exit(0)  // one icon only
} else {
    let delegate = App()
    app.delegate = delegate
    app.setActivationPolicy(.accessory)
    app.run()
}
