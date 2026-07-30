#!/usr/bin/env swift

import AppKit
import AVFoundation
import Foundation

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data("ERROR: \(message)\n".utf8))
    exit(1)
}

guard CommandLine.arguments.count >= 4 else {
    fail(
        "usage: extract_video_frames.swift VIDEO OUTPUT_DIR SECOND [SECOND ...]"
    )
}

let videoURL = URL(fileURLWithPath: CommandLine.arguments[1])
let outputURL = URL(
    fileURLWithPath: CommandLine.arguments[2],
    isDirectory: true
)
let seconds = CommandLine.arguments.dropFirst(3).map { argument -> Double in
    guard let value = Double(argument), value >= 0 else {
        fail("invalid timestamp: \(argument)")
    }
    return value
}

try FileManager.default.createDirectory(
    at: outputURL,
    withIntermediateDirectories: true
)

let asset = AVURLAsset(url: videoURL)
let generator = AVAssetImageGenerator(asset: asset)
generator.appliesPreferredTrackTransform = true
generator.requestedTimeToleranceBefore = .zero
generator.requestedTimeToleranceAfter = .zero

for second in seconds {
    let requested = CMTime(seconds: second, preferredTimescale: 600)
    let (image, actual) = try await generator.image(at: requested)
    let representation = NSBitmapImageRep(cgImage: image)
    guard let png = representation.representation(
        using: .png,
        properties: [:]
    ) else {
        fail("could not encode frame at \(second) seconds")
    }

    let label = String(format: "%05.2f", second).replacingOccurrences(
        of: ".",
        with: "_"
    )
    let destination = outputURL.appendingPathComponent("frame-\(label)s.png")
    try png.write(to: destination, options: .atomic)
    print(
        "FRAME PASS requested=\(second) actual=\(actual.seconds) "
            + "file=\(destination.path)"
    )
}
