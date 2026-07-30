#!/usr/bin/env swift

import CoreText
import Foundation

struct FontCase {
    let fileName: String
    let postScriptName: String
    let tests: [(String, [String])]
}

enum FeaturePath: String, CaseIterable {
    case liga
    case trad
}

let cases = [
    FontCase(
        fileName: "DelivlogRoundedS2T-Regular.ttf",
        postScriptName: "DelivlogRoundedS2T-Regular",
        tests: [
            (
                "太后的头发很干燥",
                [
                    "uni592A", "uni540E", "uni7684", "uni982D",
                    "uni9AEE", "uni5F88", "uni4E7E", "uni71E5",
                ]
            ),
            (
                "皇后站在后面",
                [
                    "uni7687", "uni540E", "uni7AD9", "uni5728",
                    "uni5F8C", "uni9762",
                ]
            ),
            ("倒霉", ["uni5012", "uni9709"]),
            ("恒生", ["uni6052", "uni751F"]),
            (
                "软件和视频",
                ["uni8EDF", "uni9AD4", "uni548C", "uni5F71", "uni7247"]
            ),
            (
                "鼠标内存硬盘",
                [
                    "uni6ED1", "uni9F20", "uni8A18", "uni61B6",
                    "uni9AD4", "uni786C", "uni789F",
                ]
            ),
            ("傅里叶", ["uni5085", "uni7ACB", "uni8449"]),
            (
                "对乙酰氨基酚",
                [
                    "uni5C0D", "uni4E59", "uni91AF",
                    "uni80FA", "uni57FA", "uni915A",
                ]
            ),
            (
                "窗口杯盏 仅作参考",
                [
                    "uni7A97", "uni53E3", "uni676F", "uni76DE", "space",
                    "uni50C5", "uni4F5C", "uni53C3", "uni8003",
                ]
            ),
            (
                "全国不分区代表",
                [
                    "uni5168", "uni570B", "uni4E0D", "uni5206",
                    "uni5340", "uni4EE3", "uni8868",
                ]
            ),
            (
                "程序修宪",
                ["uni7A0B", "uni5E8F", "uni4FEE", "uni61B2"]
            ),
            (
                "抽动秽语综合征",
                ["uni59A5", "uni745E", "uni6C0F", "uni75C7"]
            ),
            (
                "历史进程",
                ["uni6B77", "uni53F2", "uni9032", "uni7A0B"]
            ),
            (
                "系统进程管理",
                [
                    "uni7CFB", "uni7D71", "uni8655", "uni7406",
                    "uni7A0B", "uni5E8F", "uni7BA1", "uni7406",
                ]
            ),
            (
                "镜像对称",
                ["uni93E1", "uni50CF", "uni5C0D", "uni7A31"]
            ),
            (
                "扩展国际市场",
                [
                    "uni64F4", "uni5C55", "uni570B",
                    "uni969B", "uni5E02", "uni5834",
                ]
            ),
            (
                "纵观全局",
                ["uni7E31", "uni89C0", "uni5168", "uni5C40"]
            ),
            (
                "激活智能手机账户",
                [
                    "uni555F", "uni7528", "uni667A",
                    "uni6167", "uni578B", "uni624B",
                    "uni6A5F", "uni5E33", "uni6236",
                ]
            ),
        ]
    ),
]

let root = URL(
    fileURLWithPath: FileManager.default.currentDirectoryPath,
    isDirectory: true
)
let fontDirectory = root.appendingPathComponent("dist", isDirectory: true)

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
        let runFont = (CTRunGetAttributes(run) as NSDictionary)[kCTFontAttributeName] as! CTFont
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
        let descriptor = descriptors.first
    else {
        return nil
    }
    return CTFontCreateWithFontDescriptor(descriptor, 36, nil)
}

func suggestedLineBreaks(font: CTFont, text: String) -> [Int] {
    let attributes: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): font,
    ]
    let typesetter = CTTypesetterCreateWithAttributedString(
        NSAttributedString(string: text, attributes: attributes)
    )
    return [72.0, 108.0, 144.0, 180.0].map {
        CTTypesetterSuggestLineBreak(typesetter, 0, $0)
    }
}

var failed = false
var testCount = 0
var failureCount = 0
for featurePath in FeaturePath.allCases {
    for fontCase in cases {
        let fontURL =
            fontDirectory.appendingPathComponent(fontCase.fileName) as CFURL
        guard let loadedFont = loadFont(fontURL as URL) else {
            fputs("FAIL\tunable to load \(fontCase.fileName)\n", stderr)
            testCount += fontCase.tests.count
            failureCount += fontCase.tests.count
            failed = true
            continue
        }
        let resolvedName = CTFontCopyPostScriptName(loadedFont) as String
        if resolvedName != fontCase.postScriptName {
            fputs(
                "FAIL\t\(fontCase.fileName) resolved as \(resolvedName)\n",
                stderr
            )
            testCount += fontCase.tests.count
            failureCount += fontCase.tests.count
            failed = true
            continue
        }
        let font = fontWithFeature(loadedFont, path: featurePath)
        for (text, expected) in fontCase.tests {
            testCount += 1
            let shaped = shape(font: font, text: text)
            let invalid = shaped.map(\.0).filter {
                $0 == "gid65535"
                    || $0.hasPrefix("s2t_stage1_")
                    || $0.hasPrefix("s2t_region_")
                    || $0.hasPrefix("s2t_final_")
            }
            let actual = shaped.map(\.0).filter { $0 != "s2t_boundary" }
            let indices = shaped.map(\.1)
            let expectedIndices = Set(0..<text.utf16.count)
            let clustersPreserved =
                Set(indices) == expectedIndices && indices == indices.sorted()
            let passed =
                actual == expected && invalid.isEmpty && clustersPreserved
            print(
                "\(passed ? "PASS" : "FAIL")"
                    + "\t\(fontCase.postScriptName)"
                    + "\t\(featurePath.rawValue)\t\(text)\t"
                    + shaped.map { "\($0.0)@\($0.1)" }.joined(separator: ",")
            )
            if !passed {
                failureCount += 1
            }
            failed = failed || !passed
        }
    }
}

testCount += 1
let controlURL = fontDirectory.appendingPathComponent(
    "DelivlogRoundedS2T-Regular.ttf"
)
if let controlFont = loadFont(controlURL) {
    let disabledFont = fontWithFeaturesDisabled(controlFont)
    let shaped = shape(font: disabledFont, text: "软件和视频")
    let actual = shaped.map(\.0).filter { $0 != "s2t_boundary" }
    let fallback = [
        "s2t_in_008F6F",
        "s2t_in_004EF6",
        "s2t_in_00548C",
        "s2t_in_0089C6",
        "s2t_in_009891",
    ]
    let passed = actual == fallback
    print(
        "\(passed ? "PASS" : "FAIL")"
            + "\tDelivlogRoundedS2T-Regular"
            + "\tfeatures-off\t软件和视频\t"
            + shaped.map { "\($0.0)@\($0.1)" }.joined(separator: ",")
    )
    if !passed {
        failureCount += 1
    }
    failed = failed || !passed
} else {
    fputs("FAIL\tunable to load font for feature negative control\n", stderr)
    failureCount += 1
    failed = true
}

let wrappingText = "太后的头发很干燥"
let baseURL = root.appendingPathComponent(
    "sources/jf-openhuninn-2.1.ttf"
)
if let baseFont = loadFont(baseURL) {
    let expectedBreaks = suggestedLineBreaks(font: baseFont, text: wrappingText)
    for featurePath in FeaturePath.allCases {
        for fontCase in cases {
            testCount += 1
            let fontURL = fontDirectory.appendingPathComponent(fontCase.fileName)
            guard let loadedFont = loadFont(fontURL) else {
                failureCount += 1
                failed = true
                continue
            }
            let font = fontWithFeature(loadedFont, path: featurePath)
            let actualBreaks =
                suggestedLineBreaks(font: font, text: wrappingText)
            let passed = actualBreaks == expectedBreaks
            print(
                "\(passed ? "PASS" : "FAIL")"
                    + "\t\(fontCase.postScriptName)"
                    + "\t\(featurePath.rawValue)-line-breaks\t\(actualBreaks)"
            )
            if !passed {
                failureCount += 1
            }
            failed = failed || !passed
        }
    }
} else {
    fputs("FAIL\tunable to load base font for line-break checks\n", stderr)
    testCount += cases.count * FeaturePath.allCases.count
    failureCount += cases.count * FeaturePath.allCases.count
    failed = true
}

if CommandLine.arguments.count == 2 {
    let report: [String: Any] = [
        "schema_version": 1,
        "engine": "CoreText",
        "status": failed ? "failed" : "passed",
        "tests": testCount,
        "failures": failureCount,
    ]
    do {
        let data = try JSONSerialization.data(
            withJSONObject: report,
            options: [.prettyPrinted, .sortedKeys]
        )
        var terminatedData = data
        terminatedData.append(0x0A)
        try terminatedData.write(
            to: URL(fileURLWithPath: CommandLine.arguments[1]),
            options: .atomic
        )
    } catch {
        fputs("FAIL\tunable to write CoreText report: \(error)\n", stderr)
        failed = true
    }
} else if CommandLine.arguments.count != 1 {
    fputs("usage: coretext_check.swift [report.json]\n", stderr)
    failed = true
}

exit(failed ? 1 : 0)
