// swift-tools-version:5.9
import PackageDescription
let package = Package(name: "DRScan", platforms: [.macOS(.v14)],
    targets: [.executableTarget(name: "DRScan", path: "Sources/DRScan")])
