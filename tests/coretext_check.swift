#!/usr/bin/env swift

import CoreText
import Foundation

struct EngineManifest: Decodable {
    let schemaVersion: Int
    let referenceFont: String
    let native: NativeContract

    enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case referenceFont = "reference_font"
        case native
    }
}

struct NativeContract: Decodable {
    let features: [String]
    let cases: [NativeCase]
    let requiredConversionControl: NativeCase
    let coreTextLineBreakCases: [LineBreakCase]

    enum CodingKeys: String, CodingKey {
        case features
        case cases
        case requiredConversionControl = "required_conversion_control"
        case coreTextLineBreakCases = "coretext_line_break_cases"
    }
}

struct NativeCase: Decodable {
    let id: String
    let source: String
    let expected: String
    let expectedGlyphs: [String]

    enum CodingKeys: String, CodingKey {
        case id
        case source
        case expected
        case expectedGlyphs = "expected_glyphs"
    }
}

struct LineBreakCase: Decodable {
    let id: String
    let source: String
    let widths: [Double]
}

enum FeaturePath: String {
    case liga
    case trad
}

let root = URL(
    fileURLWithPath: FileManager.default.currentDirectoryPath,
    isDirectory: true
)

func repositoryURL(_ argument: String) -> URL {
    if argument.hasPrefix("/") {
        return URL(fileURLWithPath: argument)
    }
    return root.appendingPathComponent(argument)
}

func fontWithFeature(_ font: CTFont, path: FeaturePath) -> CTFont {
    let settings: [[CFString: Any]] = [
        [
            kCTFontOpenTypeFeatureTag: "liga" as CFString,
            kCTFontOpenTypeFeatureValue: NSNumber(
                value: path == .liga ? 1 : 0
            ),
        ],
        [
            kCTFontOpenTypeFeatureTag: "trad" as CFString,
            kCTFontOpenTypeFeatureValue: NSNumber(
                value: path == .trad ? 1 : 0
            ),
        ],
    ]
    let descriptor = CTFontDescriptorCreateWithAttributes(
        [
            kCTFontFeatureSettingsAttribute: settings,
        ] as CFDictionary
    )
    return CTFontCreateCopyWithAttributes(font, 0, nil, descriptor)
}

func fontWithFeaturesDisabled(_ font: CTFont) -> CTFont {
    let settings: [[CFString: Any]] = [
        [
            kCTFontOpenTypeFeatureTag: "liga" as CFString,
            kCTFontOpenTypeFeatureValue: NSNumber(value: 0),
        ],
        [
            kCTFontOpenTypeFeatureTag: "trad" as CFString,
            kCTFontOpenTypeFeatureValue: NSNumber(value: 0),
        ],
    ]
    let descriptor = CTFontDescriptorCreateWithAttributes(
        [
            kCTFontFeatureSettingsAttribute: settings,
        ] as CFDictionary
    )
    return CTFontCreateCopyWithAttributes(font, 0, nil, descriptor)
}

func shape(font: CTFont, text: String) -> [(String, Int)] {
    let attributes: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): font,
    ]
    let line = CTLineCreateWithAttributedString(
        NSAttributedString(string: text, attributes: attributes)
    )
    var shaped: [(String, Int)] = []
    for run in CTLineGetGlyphRuns(line) as! [CTRun] {
        let count = CTRunGetGlyphCount(run)
        var glyphs = [CGGlyph](repeating: 0, count: count)
        var indices = [CFIndex](repeating: 0, count: count)
        CTRunGetGlyphs(run, CFRange(location: 0, length: 0), &glyphs)
        CTRunGetStringIndices(run, CFRange(location: 0, length: 0), &indices)
        let attributes = CTRunGetAttributes(run) as NSDictionary
        let runFont = attributes[kCTFontAttributeName] as! CTFont
        for (glyph, index) in zip(glyphs, indices) {
            shaped.append(
                (
                    (CTFontCopyNameForGlyph(runFont, glyph) as String?)
                        ?? "gid\(glyph)",
                    index
                )
            )
        }
    }
    return shaped
}

func loadFont(_ url: URL) -> CTFont? {
    guard
        let descriptors = CTFontManagerCreateFontDescriptorsFromURL(url as CFURL)
            as? [CTFontDescriptor],
        descriptors.count == 1,
        let descriptor = descriptors.first
    else {
        return nil
    }
    return CTFontCreateWithFontDescriptor(descriptor, 36, nil)
}

func suggestedLineBreaks(
    font: CTFont,
    text: String,
    widths: [Double]
) -> [Int] {
    let attributes: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): font,
    ]
    let typesetter = CTTypesetterCreateWithAttributedString(
        NSAttributedString(string: text, attributes: attributes)
    )
    return widths.map {
        CTTypesetterSuggestLineBreak(typesetter, 0, $0)
    }
}

func shapingResult(
    font: CTFont,
    test: NativeCase,
    kind: String,
    feature: String
) -> [String: Any] {
    let shaped = shape(font: font, text: test.source)
    let invalid = shaped.map(\.0).filter {
        $0 == "gid65535"
            || $0.hasPrefix("s2t_stage1_")
            || $0.hasPrefix("s2t_region_")
            || $0.hasPrefix("s2t_final_")
    }
    let actual = shaped.map(\.0).filter { $0 != "s2t_boundary" }
    let indices = shaped.map(\.1)
    let expectedIndices = Array(0..<test.source.utf16.count)
    let uniqueIndices = Array(Set(indices)).sorted()
    let clustersPreserved =
        indices == indices.sorted()
        && uniqueIndices == expectedIndices
    let glyphsMatch = actual == test.expectedGlyphs
    let passed = glyphsMatch && invalid.isEmpty && clustersPreserved
    print(
        "\(passed ? "PASS" : "FAIL")"
            + "\tDelivlogRoundedS2T-Regular"
            + "\t\(feature)\t\(test.id)\t"
            + shaped.map { "\($0.0)@\($0.1)" }.joined(separator: ",")
    )
    return [
        "kind": kind,
        "id": test.id,
        "feature": feature,
        "source": test.source,
        "expected": test.expected,
        "source_utf16_units": test.source.utf16.count,
        "expected_codepoints": test.expected.count,
        "expected_glyphs": test.expectedGlyphs,
        "actual_glyphs": actual,
        "invalid_glyphs": invalid,
        "cluster_indices": uniqueIndices,
        "glyphs_match": glyphsMatch,
        "invalid_glyphs_absent": invalid.isEmpty,
        "clusters_preserved": clustersPreserved,
        "passed": passed,
    ]
}

guard CommandLine.arguments.count == 3 else {
    fputs(
        "usage: coretext_check.swift <engine_cases.json> <report.json>\n",
        stderr
    )
    exit(2)
}

let manifestURL = repositoryURL(CommandLine.arguments[1])
let reportURL = repositoryURL(CommandLine.arguments[2])
let manifest: EngineManifest
do {
    let data = try Data(contentsOf: manifestURL)
    manifest = try JSONDecoder().decode(EngineManifest.self, from: data)
} catch {
    fputs("FAIL\tunable to load engine manifest: \(error)\n", stderr)
    exit(2)
}
guard
    manifest.schemaVersion == 1,
    manifest.native.features == ["liga", "trad"],
    manifest.native.cases.count == 30,
    manifest.native.coreTextLineBreakCases.count == 1
else {
    fputs("FAIL\tunsupported or incomplete engine manifest\n", stderr)
    exit(2)
}

let fontURL = root.appendingPathComponent(
    "dist/DelivlogRoundedS2T-Regular.ttf"
)
let referenceURL = root.appendingPathComponent(manifest.referenceFont)
guard
    let loadedFont = loadFont(fontURL),
    let referenceFont = loadFont(referenceURL)
else {
    fputs("FAIL\tunable to load release or reference font\n", stderr)
    exit(2)
}
let resolvedName = CTFontCopyPostScriptName(loadedFont) as String
guard resolvedName == "DelivlogRoundedS2T-Regular" else {
    fputs(
        "FAIL\tfont resolved as \(resolvedName), expected "
            + "DelivlogRoundedS2T-Regular\n",
        stderr
    )
    exit(2)
}

var results: [[String: Any]] = []
for featureName in manifest.native.features {
    guard let feature = FeaturePath(rawValue: featureName) else {
        fputs("FAIL\tunsupported CoreText feature: \(featureName)\n", stderr)
        exit(2)
    }
    let featureFont = fontWithFeature(loadedFont, path: feature)
    for test in manifest.native.cases {
        results.append(
            shapingResult(
                font: featureFont,
                test: test,
                kind: "shaping",
                feature: featureName
            )
        )
    }
}

let control = manifest.native.requiredConversionControl
results.append(
    shapingResult(
        font: fontWithFeaturesDisabled(loadedFont),
        test: control,
        kind: "required-conversion",
        feature: "required-conversion"
    )
)

for test in manifest.native.coreTextLineBreakCases {
    let referenceBreaks = suggestedLineBreaks(
        font: referenceFont,
        text: test.source,
        widths: test.widths
    )
    for featureName in manifest.native.features {
        guard let feature = FeaturePath(rawValue: featureName) else {
            fputs("FAIL\tunsupported CoreText feature: \(featureName)\n", stderr)
            exit(2)
        }
        let actualBreaks = suggestedLineBreaks(
            font: fontWithFeature(loadedFont, path: feature),
            text: test.source,
            widths: test.widths
        )
        let passed = actualBreaks == referenceBreaks
        print(
            "\(passed ? "PASS" : "FAIL")"
                + "\tDelivlogRoundedS2T-Regular"
                + "\t\(featureName)-line-breaks\t\(test.id)\t\(actualBreaks)"
        )
        results.append(
            [
                "kind": "line-break",
                "id": test.id,
                "feature": featureName,
                "source": test.source,
                "widths": test.widths,
                "reference_breaks": referenceBreaks,
                "actual_breaks": actualBreaks,
                "passed": passed,
            ]
        )
    }
}

let failureCount = results.filter { $0["passed"] as? Bool != true }.count
let report: [String: Any] = [
    "schema_version": 2,
    "engine": "CoreText",
    "status": failureCount == 0 ? "passed" : "failed",
    "tests": results.count,
    "failures": failureCount,
    "results": results,
]
do {
    let data = try JSONSerialization.data(
        withJSONObject: report,
        options: [.prettyPrinted, .sortedKeys]
    )
    var terminatedData = data
    terminatedData.append(0x0A)
    try terminatedData.write(to: reportURL, options: .atomic)
} catch {
    fputs("FAIL\tunable to write CoreText report: \(error)\n", stderr)
    exit(2)
}

exit(failureCount == 0 ? 0 : 1)
