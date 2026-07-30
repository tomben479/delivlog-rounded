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
            return "features-off";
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
    std::string label;
    std::string feature;
    bool passed = false;
    bool glyphsMatch = false;
    bool clustersPreserved = false;
    bool expectedStable = false;
    UINT32 sourceUnits = 0;
    UINT32 expectedUnits = 0;
    UINT32 expectedVisibleGlyphs = 0;
    UINT32 visibleGlyphs = 0;
    UINT32 rawGlyphs = 0;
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
    FeatureMode featureMode) {
    const ShapeResult shaped =
        Shape(font, test.input, featureMode);
    // The release font's cmap intentionally points many code points at
    // intermediate input glyphs. The locked base font supplies the literal
    // final glyph IDs; the build preserves its glyph order as a prefix.
    const std::vector<UINT16> expectedGlyphs =
        NominalGlyphs(
            featureMode == FeatureMode::Disabled
                ? font.face.Get()
                : reference.face.Get(),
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
    const CaseResult result = {
        test.label,
        FeatureModeName(featureMode),
        passed,
        glyphsMatch,
        clustersPreserved,
        expectedStable,
        static_cast<UINT32>(test.input.size()),
        static_cast<UINT32>(test.expected.size()),
        static_cast<UINT32>(expectedGlyphs.size()),
        static_cast<UINT32>(shaped.visibleGlyphs.size()),
        shaped.rawGlyphCount,
    };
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
        << "  \"schema_version\": 1,\n"
        << "  \"engine\": \"DirectWrite\",\n"
        << "  \"status\": \""
        << (failures == 0 ? "passed" : "failed") << "\",\n"
        << "  \"tests\": " << results.size() << ",\n"
        << "  \"failures\": " << failures << ",\n"
        << "  \"results\": [\n";
    for (std::size_t index = 0; index < results.size(); ++index) {
        const CaseResult& result = results[index];
        output
            << "    {\n"
            << "      \"label\": \"" << result.label << "\",\n"
            << "      \"feature\": \"" << result.feature << "\",\n"
            << "      \"passed\": "
            << (result.passed ? "true" : "false") << ",\n"
            << "      \"glyphs_match\": "
            << (result.glyphsMatch ? "true" : "false") << ",\n"
            << "      \"clusters_preserved\": "
            << (result.clustersPreserved ? "true" : "false") << ",\n"
            << "      \"expected_stable\": "
            << (result.expectedStable ? "true" : "false") << ",\n"
            << "      \"source_units\": " << result.sourceUnits << ",\n"
            << "      \"expected_units\": "
            << result.expectedUnits << ",\n"
            << "      \"expected_visible_glyphs\": "
            << result.expectedVisibleGlyphs << ",\n"
            << "      \"visible_glyphs\": "
            << result.visibleGlyphs << ",\n"
            << "      \"raw_glyphs\": " << result.rawGlyphs << "\n"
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
        const std::vector<TestCase> cases = {
            {
                "context-hair",
                L"太后的头发很干燥",
                L"太后的頭髮很乾燥",
            },
            {
                "context-empress",
                L"皇后站在后面",
                L"皇后站在後面",
            },
            {
                "software-video",
                L"软件和视频",
                L"軟體和影片",
            },
            {
                "tech-terms",
                L"鼠标内存硬盘",
                L"滑鼠記憶體硬碟",
            },
            {
                "national-representative",
                L"全国不分区代表",
                L"全國不分區代表",
            },
            {
                "constitution",
                L"程序修宪",
                L"程序修憲",
            },
            {
                "context-window",
                L"窗口杯盏",
                L"窗口杯盞",
            },
            {
                "context-window-with-boundary",
                L"窗口杯盏 仅作参考",
                L"窗口杯盞 僅作參考",
            },
            {
                "subtitle-punctuation",
                L"太后的头发很干燥，窗口杯盏仅作参考。",
                L"太后的頭髮很乾燥，窗口杯盞僅作參考。",
            },
            {
                "negative-mold",
                L"倒霉",
                L"倒霉",
            },
            {
                "context-heng",
                L"恒生",
                L"恒生",
            },
            {
                "scientific-fourier",
                L"傅里叶",
                L"傅立葉",
            },
            {
                "medical-acetaminophen",
                L"对乙酰氨基酚",
                L"對乙醯胺基酚",
            },
            {
                "length-reduction",
                L"抽动秽语综合征",
                L"妥瑞氏症",
            },
            {
                "semantic-process-general",
                L"历史进程",
                L"歷史進程",
            },
            {
                "semantic-process-technical",
                L"系统进程管理",
                L"系統處理程序管理",
            },
            {
                "semantic-image-general",
                L"镜像对称",
                L"鏡像對稱",
            },
            {
                "semantic-extension-general",
                L"扩展国际市场",
                L"擴展國際市場",
            },
            {
                "semantic-global-general",
                L"纵观全局",
                L"縱觀全局",
            },
            {
                "semantic-compound",
                L"激活智能手机账户",
                L"啟用智慧型手機帳戶",
            },
        };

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
            "features-off-control",
            L"软件和视频",
            L"软件和视频",
        };
        results.push_back(
            RunCase(
                font,
                reference,
                disabledControl,
                FeatureMode::Disabled));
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
