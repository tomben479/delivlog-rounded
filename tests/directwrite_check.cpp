#include <windows.h>

#include <dwrite.h>
#include <wrl/client.h>

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "engine_cases.generated.hpp"

using Microsoft::WRL::ComPtr;

namespace {

constexpr wchar_t kLocaleName[] = L"zh-TW";

void ThrowIfFailed(HRESULT result, const char* operation) {
    if (FAILED(result)) {
        char buffer[16] = {};
        std::snprintf(
            buffer,
            sizeof(buffer),
            "%08lx",
            static_cast<unsigned long>(result));
        throw std::runtime_error(
            std::string(operation) + " failed with HRESULT 0x" + buffer);
    }
}

class AnalysisSource final : public IDWriteTextAnalysisSource {
public:
    explicit AnalysisSource(std::wstring text) : text_(std::move(text)) {}

    HRESULT STDMETHODCALLTYPE QueryInterface(
        REFIID interfaceId,
        void** object) override {
        if (object == nullptr) {
            return E_POINTER;
        }
        *object = nullptr;
        if (interfaceId == __uuidof(IUnknown) ||
            interfaceId == __uuidof(IDWriteTextAnalysisSource)) {
            *object = static_cast<IDWriteTextAnalysisSource*>(this);
            AddRef();
            return S_OK;
        }
        return E_NOINTERFACE;
    }

    ULONG STDMETHODCALLTYPE AddRef() override {
        return ++referenceCount_;
    }

    ULONG STDMETHODCALLTYPE Release() override {
        const ULONG count = --referenceCount_;
        if (count == 0) {
            delete this;
        }
        return count;
    }

    HRESULT STDMETHODCALLTYPE GetTextAtPosition(
        UINT32 textPosition,
        WCHAR const** textString,
        UINT32* textLength) override {
        if (textString == nullptr || textLength == nullptr) {
            return E_POINTER;
        }
        if (textPosition >= text_.size()) {
            *textString = nullptr;
            *textLength = 0;
            return S_OK;
        }
        *textString = text_.data() + textPosition;
        *textLength = static_cast<UINT32>(text_.size() - textPosition);
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE GetTextBeforePosition(
        UINT32 textPosition,
        WCHAR const** textString,
        UINT32* textLength) override {
        if (textString == nullptr || textLength == nullptr) {
            return E_POINTER;
        }
        if (textPosition == 0 || text_.empty()) {
            *textString = nullptr;
            *textLength = 0;
            return S_OK;
        }
        const UINT32 clampedPosition =
            (std::min)(textPosition, static_cast<UINT32>(text_.size()));
        *textString = text_.data();
        *textLength = clampedPosition;
        return S_OK;
    }

    DWRITE_READING_DIRECTION STDMETHODCALLTYPE
    GetParagraphReadingDirection() override {
        return DWRITE_READING_DIRECTION_LEFT_TO_RIGHT;
    }

    HRESULT STDMETHODCALLTYPE GetLocaleName(
        UINT32 textPosition,
        UINT32* textLength,
        WCHAR const** localeName) override {
        if (textLength == nullptr || localeName == nullptr) {
            return E_POINTER;
        }
        *textLength = textPosition >= text_.size()
            ? 0
            : static_cast<UINT32>(text_.size() - textPosition);
        *localeName = kLocaleName;
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE GetNumberSubstitution(
        UINT32 textPosition,
        UINT32* textLength,
        IDWriteNumberSubstitution** numberSubstitution) override {
        if (textLength == nullptr || numberSubstitution == nullptr) {
            return E_POINTER;
        }
        *textLength = textPosition >= text_.size()
            ? 0
            : static_cast<UINT32>(text_.size() - textPosition);
        *numberSubstitution = nullptr;
        return S_OK;
    }

private:
    std::atomic<ULONG> referenceCount_{1};
    std::wstring text_;
};

struct ScriptRun {
    UINT32 textPosition = 0;
    UINT32 textLength = 0;
    DWRITE_SCRIPT_ANALYSIS analysis{};
};

class AnalysisSink final : public IDWriteTextAnalysisSink {
public:
    explicit AnalysisSink(UINT32 totalLength)
        : totalLength_(totalLength) {}

    HRESULT STDMETHODCALLTYPE QueryInterface(
        REFIID interfaceId,
        void** object) override {
        if (object == nullptr) {
            return E_POINTER;
        }
        *object = nullptr;
        if (interfaceId == __uuidof(IUnknown) ||
            interfaceId == __uuidof(IDWriteTextAnalysisSink)) {
            *object = static_cast<IDWriteTextAnalysisSink*>(this);
            AddRef();
            return S_OK;
        }
        return E_NOINTERFACE;
    }

    ULONG STDMETHODCALLTYPE AddRef() override {
        return ++referenceCount_;
    }

    ULONG STDMETHODCALLTYPE Release() override {
        const ULONG count = --referenceCount_;
        if (count == 0) {
            delete this;
        }
        return count;
    }

    HRESULT STDMETHODCALLTYPE SetScriptAnalysis(
        UINT32 textPosition,
        UINT32 textLength,
        DWRITE_SCRIPT_ANALYSIS const* scriptAnalysis) override {
        if (scriptAnalysis == nullptr) {
            return E_POINTER;
        }
        if (
            textLength == 0
            || textPosition > totalLength_
            || textLength > totalLength_ - textPosition) {
            return E_INVALIDARG;
        }
        runs_.push_back({
            textPosition,
            textLength,
            *scriptAnalysis,
        });
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE SetLineBreakpoints(
        UINT32,
        UINT32,
        DWRITE_LINE_BREAKPOINT const*) override {
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE SetBidiLevel(
        UINT32,
        UINT32,
        UINT8,
        UINT8) override {
        return S_OK;
    }

    HRESULT STDMETHODCALLTYPE SetNumberSubstitution(
        UINT32,
        UINT32,
        IDWriteNumberSubstitution*) override {
        return S_OK;
    }

    const std::vector<ScriptRun>& Runs() const {
        return runs_;
    }

private:
    std::atomic<ULONG> referenceCount_{1};
    UINT32 totalLength_;
    std::vector<ScriptRun> runs_;
};

struct FontHandles {
    ComPtr<IDWriteFactory> factory;
    ComPtr<IDWriteFontFace> face;
    ComPtr<IDWriteTextAnalyzer> analyzer;
};

std::wstring AbsolutePath(const wchar_t* path) {
    const DWORD required = GetFullPathNameW(path, 0, nullptr, nullptr);
    if (required == 0) {
        ThrowIfFailed(HRESULT_FROM_WIN32(GetLastError()), "GetFullPathNameW");
    }
    std::vector<wchar_t> buffer(required);
    const DWORD written =
        GetFullPathNameW(path, required, buffer.data(), nullptr);
    if (written == 0 || written >= required) {
        ThrowIfFailed(HRESULT_FROM_WIN32(GetLastError()), "GetFullPathNameW");
    }
    return std::wstring(buffer.data(), written);
}

FontHandles LoadFont(const wchar_t* path) {
    FontHandles handles;
    ThrowIfFailed(
        DWriteCreateFactory(
            DWRITE_FACTORY_TYPE_ISOLATED,
            __uuidof(IDWriteFactory),
            reinterpret_cast<IUnknown**>(
                handles.factory.GetAddressOf())),
        "DWriteCreateFactory");

    ComPtr<IDWriteFontFile> file;
    const std::wstring absolutePath = AbsolutePath(path);
    ThrowIfFailed(
        handles.factory->CreateFontFileReference(
            absolutePath.c_str(),
            nullptr,
            &file),
        "CreateFontFileReference");

    BOOL isSupported = FALSE;
    DWRITE_FONT_FILE_TYPE fileType = DWRITE_FONT_FILE_TYPE_UNKNOWN;
    DWRITE_FONT_FACE_TYPE faceType = DWRITE_FONT_FACE_TYPE_UNKNOWN;
    UINT32 faceCount = 0;
    ThrowIfFailed(
        file->Analyze(
            &isSupported,
            &fileType,
            &faceType,
            &faceCount),
        "IDWriteFontFile::Analyze");
    if (!isSupported || faceCount != 1) {
        throw std::runtime_error(
            "DirectWrite did not recognize exactly one supported font face");
    }

    IDWriteFontFile* files[] = {file.Get()};
    ThrowIfFailed(
        handles.factory->CreateFontFace(
            faceType,
            1,
            files,
            0,
            DWRITE_FONT_SIMULATIONS_NONE,
            &handles.face),
        "CreateFontFace");
    ThrowIfFailed(
        handles.factory->CreateTextAnalyzer(&handles.analyzer),
        "CreateTextAnalyzer");
    return handles;
}

std::vector<ScriptRun> AnalyzeScripts(
    IDWriteTextAnalyzer* analyzer,
    const std::wstring& text) {
    ComPtr<IDWriteTextAnalysisSource> source;
    source.Attach(new AnalysisSource(text));
    ComPtr<IDWriteTextAnalysisSink> sink;
    auto* concreteSink =
        new AnalysisSink(static_cast<UINT32>(text.size()));
    sink.Attach(concreteSink);

    ThrowIfFailed(
        analyzer->AnalyzeScript(
            source.Get(),
            0,
            static_cast<UINT32>(text.size()),
            sink.Get()),
        "AnalyzeScript");
    std::vector<ScriptRun> runs = concreteSink->Runs();
    if (runs.empty()) {
        throw std::runtime_error("AnalyzeScript returned no analysis");
    }
    std::sort(
        runs.begin(),
        runs.end(),
        [](const ScriptRun& left, const ScriptRun& right) {
            return left.textPosition < right.textPosition;
        });
    UINT32 expectedPosition = 0;
    for (const ScriptRun& run : runs) {
        if (run.textPosition != expectedPosition) {
            throw std::runtime_error(
                "AnalyzeScript returned overlapping or incomplete runs");
        }
        expectedPosition += run.textLength;
    }
    if (expectedPosition != text.size()) {
        throw std::runtime_error(
            "AnalyzeScript did not cover the complete test string");
    }
    return runs;
}

struct ShapeResult {
    std::vector<UINT16> clusterMap;
    std::vector<UINT16> visibleGlyphs;
    UINT32 rawGlyphCount = 0;
};

enum class FeatureMode {
    Liga,
    Trad,
    Disabled,
};

const char* FeatureModeName(FeatureMode mode) {
    switch (mode) {
        case FeatureMode::Liga:
            return "liga";
        case FeatureMode::Trad:
            return "trad";
        case FeatureMode::Disabled:
            return "required-conversion";
    }
    return "unknown";
}

ShapeResult Shape(
    const FontHandles& font,
    const std::wstring& text,
    FeatureMode featureMode) {
    if (text.empty() || text.size() > UINT16_MAX) {
        throw std::runtime_error("Test text has an unsupported length");
    }
    const UINT32 textLength = static_cast<UINT32>(text.size());
    const std::vector<ScriptRun> scriptRuns =
        AnalyzeScripts(font.analyzer.Get(), text);

    DWRITE_FONT_FEATURE featureValues[] = {
        {
            DWRITE_FONT_FEATURE_TAG_STANDARD_LIGATURES,
            featureMode == FeatureMode::Liga ? 1U : 0U,
        },
        {
            DWRITE_FONT_FEATURE_TAG_TRADITIONAL_FORMS,
            featureMode == FeatureMode::Trad ? 1U : 0U,
        },
    };
    DWRITE_TYPOGRAPHIC_FEATURES featureSet = {
        featureValues,
        static_cast<UINT32>(_countof(featureValues)),
    };
    const DWRITE_TYPOGRAPHIC_FEATURES* featureSets[] = {&featureSet};
    std::vector<UINT16> clusterMap(textLength);
    std::vector<UINT16> glyphIndices;
    glyphIndices.reserve(textLength * 2);
    for (const ScriptRun& run : scriptRuns) {
        const UINT32 maxGlyphCount = run.textLength * 4 + 32;
        std::vector<UINT16> localClusterMap(run.textLength);
        std::vector<DWRITE_SHAPING_TEXT_PROPERTIES> textProperties(
            run.textLength);
        std::vector<UINT16> localGlyphIndices(maxGlyphCount);
        std::vector<DWRITE_SHAPING_GLYPH_PROPERTIES> glyphProperties(
            maxGlyphCount);
        UINT32 actualGlyphCount = 0;
        const UINT32 featureRangeLengths[] = {run.textLength};

        ThrowIfFailed(
            font.analyzer->GetGlyphs(
                text.data() + run.textPosition,
                run.textLength,
                font.face.Get(),
                FALSE,
                FALSE,
                &run.analysis,
                kLocaleName,
                nullptr,
                featureSets,
                featureRangeLengths,
                1,
                maxGlyphCount,
                localClusterMap.data(),
                textProperties.data(),
                localGlyphIndices.data(),
                glyphProperties.data(),
                &actualGlyphCount),
            "IDWriteTextAnalyzer::GetGlyphs");

        const std::size_t glyphOffset = glyphIndices.size();
        if (glyphOffset + actualGlyphCount > UINT16_MAX) {
            throw std::runtime_error(
                "DirectWrite produced too many glyphs for the test");
        }
        for (UINT32 index = 0; index < run.textLength; ++index) {
            clusterMap[run.textPosition + index] =
                static_cast<UINT16>(
                    glyphOffset + localClusterMap[index]);
        }
        glyphIndices.insert(
            glyphIndices.end(),
            localGlyphIndices.begin(),
            localGlyphIndices.begin() + actualGlyphCount);
    }

    const UINT32 rawGlyphCount =
        static_cast<UINT32>(glyphIndices.size());
    std::vector<DWRITE_GLYPH_METRICS> metrics(rawGlyphCount);
    ThrowIfFailed(
        font.face->GetDesignGlyphMetrics(
            glyphIndices.data(),
            rawGlyphCount,
            metrics.data(),
            FALSE),
        "GetDesignGlyphMetrics");

    std::vector<UINT16> visibleGlyphs;
    for (UINT32 index = 0; index < rawGlyphCount; ++index) {
        if (metrics[index].advanceWidth != 0) {
            visibleGlyphs.push_back(glyphIndices[index]);
        }
    }
    return {
        std::move(clusterMap),
        std::move(visibleGlyphs),
        rawGlyphCount,
    };
}

std::vector<UINT16> NominalGlyphs(
    IDWriteFontFace* face,
    const std::wstring& text) {
    std::vector<UINT32> codePoints;
    codePoints.reserve(text.size());
    for (const wchar_t character : text) {
        if (character >= 0xD800 && character <= 0xDFFF) {
            throw std::runtime_error(
                "DirectWrite test fixtures must contain BMP characters");
        }
        codePoints.push_back(static_cast<UINT32>(character));
    }

    std::vector<UINT16> glyphIndices(codePoints.size());
    ThrowIfFailed(
        face->GetGlyphIndices(
            codePoints.data(),
            static_cast<UINT32>(codePoints.size()),
            glyphIndices.data()),
        "IDWriteFontFace::GetGlyphIndices");
    for (const UINT16 glyphIndex : glyphIndices) {
        if (glyphIndex == 0) {
            throw std::runtime_error(
                "Expected reference character maps to .notdef");
        }
    }
    return glyphIndices;
}

struct TestCase {
    const char* label;
    std::wstring input;
    std::wstring expected;
};

struct CaseResult {
    std::string kind;
    std::string id;
    std::string feature;
    std::wstring source;
    std::wstring expected;
    bool passed = false;
    bool glyphsMatch = false;
    bool clustersPreserved = false;
    bool expectedStable = false;
    UINT32 sourceUnits = 0;
    UINT32 expectedCodepoints = 0;
    UINT32 expectedUtf16Units = 0;
    UINT32 expectedVisibleGlyphs = 0;
    UINT32 visibleGlyphs = 0;
    UINT32 rawGlyphs = 0;
    std::vector<UINT16> clusterMap;
    std::vector<UINT16> expectedGlyphIds;
    std::vector<UINT16> visibleGlyphIds;
};

bool ClustersPreserved(
    const ShapeResult& shaped,
    std::size_t sourceUnits) {
    bool preserved = shaped.clusterMap.size() == sourceUnits;
    for (std::size_t index = 0;
         preserved && index < shaped.clusterMap.size();
         ++index) {
        preserved =
            shaped.clusterMap[index] < shaped.rawGlyphCount
            && (
                index == 0
                || shaped.clusterMap[index]
                    > shaped.clusterMap[index - 1]);
    }
    return preserved;
}

CaseResult RunCase(
    const FontHandles& font,
    const FontHandles& reference,
    const TestCase& test,
    FeatureMode featureMode,
    const char* kind = "shaping") {
    const ShapeResult shaped =
        Shape(font, test.input, featureMode);
    // The release font's cmap intentionally points many code points at
    // intermediate input glyphs. The locked base font supplies the literal
    // final glyph IDs; the build preserves its glyph order as a prefix.
    const std::vector<UINT16> expectedGlyphs =
        NominalGlyphs(
            reference.face.Get(),
            test.expected);
    const ShapeResult shapedExpected =
        Shape(font, test.expected, featureMode);

    const bool clustersPreserved =
        ClustersPreserved(shaped, test.input.size());
    const bool expectedStable =
        ClustersPreserved(shapedExpected, test.expected.size())
        && shapedExpected.visibleGlyphs == expectedGlyphs;
    const bool glyphsMatch =
        shaped.visibleGlyphs == expectedGlyphs;
    const bool passed =
        clustersPreserved && expectedStable && glyphsMatch;
    CaseResult result;
    result.kind = kind;
    result.id = test.label;
    result.feature = FeatureModeName(featureMode);
    result.source = test.input;
    result.expected = test.expected;
    result.passed = passed;
    result.glyphsMatch = glyphsMatch;
    result.clustersPreserved = clustersPreserved;
    result.expectedStable = expectedStable;
    result.sourceUnits = static_cast<UINT32>(test.input.size());
    result.expectedCodepoints = static_cast<UINT32>(test.expected.size());
    result.expectedUtf16Units = static_cast<UINT32>(test.expected.size());
    result.expectedVisibleGlyphs =
        static_cast<UINT32>(expectedGlyphs.size());
    result.visibleGlyphs =
        static_cast<UINT32>(shaped.visibleGlyphs.size());
    result.rawGlyphs = shaped.rawGlyphCount;
    result.clusterMap = shaped.clusterMap;
    result.expectedGlyphIds = expectedGlyphs;
    result.visibleGlyphIds = shaped.visibleGlyphs;
    std::cout
        << (passed ? "PASS" : "FAIL")
        << '\t' << test.label
        << '\t' << FeatureModeName(featureMode)
        << "\tvisible=" << shaped.visibleGlyphs.size()
        << "\traw=" << shaped.rawGlyphCount
        << "\tclusters="
        << (clustersPreserved ? "preserved" : "broken")
        << "\texpected="
        << (expectedStable ? "stable" : "unstable")
        << '\n';
    return result;
}

std::string WideToUtf8(const std::wstring& value) {
    if (value.empty()) {
        return {};
    }
    const int length = WideCharToMultiByte(
        CP_UTF8,
        WC_ERR_INVALID_CHARS,
        value.data(),
        static_cast<int>(value.size()),
        nullptr,
        0,
        nullptr,
        nullptr);
    if (length <= 0) {
        ThrowIfFailed(
            HRESULT_FROM_WIN32(GetLastError()),
            "WideCharToMultiByte(size)");
    }
    std::string encoded(static_cast<std::size_t>(length), '\0');
    const int written = WideCharToMultiByte(
        CP_UTF8,
        WC_ERR_INVALID_CHARS,
        value.data(),
        static_cast<int>(value.size()),
        encoded.data(),
        length,
        nullptr,
        nullptr);
    if (written != length) {
        ThrowIfFailed(
            HRESULT_FROM_WIN32(GetLastError()),
            "WideCharToMultiByte(data)");
    }
    return encoded;
}

std::string JsonEscape(const std::string& value) {
    std::string escaped;
    escaped.reserve(value.size() + 8);
    for (const unsigned char character : value) {
        switch (character) {
            case '"':
                escaped += "\\\"";
                break;
            case '\\':
                escaped += "\\\\";
                break;
            case '\b':
                escaped += "\\b";
                break;
            case '\f':
                escaped += "\\f";
                break;
            case '\n':
                escaped += "\\n";
                break;
            case '\r':
                escaped += "\\r";
                break;
            case '\t':
                escaped += "\\t";
                break;
            default:
                if (character < 0x20) {
                    char buffer[7] = {};
                    std::snprintf(
                        buffer,
                        sizeof(buffer),
                        "\\u%04x",
                        static_cast<unsigned int>(character));
                    escaped += buffer;
                } else {
                    escaped += static_cast<char>(character);
                }
        }
    }
    return escaped;
}

void WriteUInt16Array(
    std::ofstream& output,
    const std::vector<UINT16>& values) {
    output << '[';
    for (std::size_t index = 0; index < values.size(); ++index) {
        if (index != 0) {
            output << ", ";
        }
        output << values[index];
    }
    output << ']';
}

void WriteReport(
    const wchar_t* path,
    const std::vector<CaseResult>& results) {
    const std::filesystem::path outputPath(AbsolutePath(path));
    std::ofstream output(outputPath, std::ios::binary);
    if (!output) {
        throw std::runtime_error("Unable to create DirectWrite report");
    }
    const UINT32 failures = static_cast<UINT32>(std::count_if(
        results.begin(),
        results.end(),
        [](const CaseResult& result) {
            return !result.passed;
        }));
    output
        << "{\n"
        << "  \"schema_version\": 2,\n"
        << "  \"engine\": \"DirectWrite\",\n"
        << "  \"status\": \""
        << (failures == 0 ? "passed" : "failed") << "\",\n"
        << "  \"tests\": " << results.size() << ",\n"
        << "  \"failures\": " << failures << ",\n"
        << "  \"fixture_manifest_sha256\": \""
        << EngineCasesGenerated::kManifestSha256 << "\",\n"
        << "  \"results\": [\n";
    for (std::size_t index = 0; index < results.size(); ++index) {
        const CaseResult& result = results[index];
        output
            << "    {\n"
            << "      \"kind\": \"" << JsonEscape(result.kind) << "\",\n"
            << "      \"id\": \"" << JsonEscape(result.id) << "\",\n"
            << "      \"feature\": \"" << JsonEscape(result.feature)
            << "\",\n"
            << "      \"source\": \""
            << JsonEscape(WideToUtf8(result.source)) << "\",\n"
            << "      \"expected\": \""
            << JsonEscape(WideToUtf8(result.expected)) << "\",\n"
            << "      \"passed\": "
            << (result.passed ? "true" : "false") << ",\n"
            << "      \"glyphs_match\": "
            << (result.glyphsMatch ? "true" : "false") << ",\n"
            << "      \"clusters_preserved\": "
            << (result.clustersPreserved ? "true" : "false") << ",\n"
            << "      \"expected_stable\": "
            << (result.expectedStable ? "true" : "false") << ",\n"
            << "      \"source_utf16_units\": "
            << result.sourceUnits << ",\n"
            << "      \"expected_codepoints\": "
            << result.expectedCodepoints << ",\n"
            << "      \"expected_utf16_units\": "
            << result.expectedUtf16Units << ",\n"
            << "      \"expected_visible_glyphs\": "
            << result.expectedVisibleGlyphs << ",\n"
            << "      \"visible_glyphs\": "
            << result.visibleGlyphs << ",\n"
            << "      \"raw_glyphs\": " << result.rawGlyphs << ",\n"
            << "      \"cluster_map\": ";
        WriteUInt16Array(output, result.clusterMap);
        output << ",\n      \"expected_glyph_ids\": ";
        WriteUInt16Array(output, result.expectedGlyphIds);
        output << ",\n      \"visible_glyph_ids\": ";
        WriteUInt16Array(output, result.visibleGlyphIds);
        output << "\n"
            << "    }" << (index + 1 == results.size() ? "\n" : ",\n");
    }
    output
        << "  ]\n"
        << "}\n";
}

}  // namespace

int wmain(int argumentCount, wchar_t** arguments) {
    if (argumentCount != 4) {
        std::cerr
            << "usage: directwrite_check.exe "
            << "<font.ttf> <reference.ttf> <report.json>\n";
        return 2;
    }

    try {
        const FontHandles font = LoadFont(arguments[1]);
        const FontHandles reference = LoadFont(arguments[2]);
        std::vector<TestCase> cases;
        cases.reserve(
            sizeof(EngineCasesGenerated::kNativeCases)
            / sizeof(EngineCasesGenerated::kNativeCases[0]));
        for (const auto& fixture : EngineCasesGenerated::kNativeCases) {
            cases.push_back({fixture.id, fixture.source, fixture.expected});
        }

        std::vector<CaseResult> results;
        results.reserve(cases.size() * 2 + 1);
        for (const FeatureMode featureMode :
             {FeatureMode::Liga, FeatureMode::Trad}) {
            for (const TestCase& test : cases) {
                results.push_back(
                    RunCase(font, reference, test, featureMode));
            }
        }
        const TestCase disabledControl = {
            EngineCasesGenerated::kRequiredConversionControl.id,
            EngineCasesGenerated::kRequiredConversionControl.source,
            EngineCasesGenerated::kRequiredConversionControl.expected,
        };
        results.push_back(
            RunCase(
                font,
                reference,
                disabledControl,
                FeatureMode::Disabled,
                "required-conversion"));
        const UINT32 failureCount =
            static_cast<UINT32>(std::count_if(
                results.begin(),
                results.end(),
                [](const CaseResult& result) {
                    return !result.passed;
                }));
        WriteReport(arguments[3], results);
        return failureCount == 0 ? 0 : 1;
    } catch (const std::exception& error) {
        std::cerr << "FAIL\t" << error.what() << '\n';
        return 2;
    }
}
