// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Tiny",
    platforms: [.macOS(.v15)],
    products: [.library(name: "Tiny", targets: ["Tiny"])],
    targets: [
        .target(name: "Tiny"),
        .testTarget(name: "TinyTests", dependencies: ["Tiny"]),
    ]
)
