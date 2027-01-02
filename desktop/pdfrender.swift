import Foundation
import PDFKit
import CoreGraphics
import ImageIO

// Native macOS PDFKit -> high-DPI PNG renderer & full-text bounding-box search.
// Usage:
//   pdfrender <input.pdf> <output_dir> [scale=2.0]
//   pdfrender --search <input.pdf> <query>

let args = CommandLine.arguments
guard args.count >= 3 else {
    fputs("Usage: pdfrender <input.pdf> <output_dir> [scale] | pdfrender --search <input.pdf> <query>\n", stderr)
    exit(1)
}

if args[1] == "--search" {
    guard args.count >= 4 else {
        fputs("Usage: pdfrender --search <input.pdf> <query>\n", stderr)
        exit(1)
    }
    let pdfPath = args[2]
    let query = args[3]
    guard let doc = PDFDocument(url: URL(fileURLWithPath: pdfPath)) else {
        fputs("Failed to open PDF: \(pdfPath)\n", stderr)
        exit(2)
    }
    var matches: [[String: Any]] = []
    if !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        let selections = doc.findString(query, withOptions: [.caseInsensitive])
        for sel in selections.prefix(120) {
            guard let page = sel.pages.first else { continue }
            let pageIdx = doc.index(for: page)
            var boxType: PDFDisplayBox = .cropBox
            var rawBounds = page.bounds(for: .cropBox)
            if rawBounds.width < 1 || rawBounds.height < 1 {
                boxType = .mediaBox
                rawBounds = page.bounds(for: .mediaBox)
            }
            let xf = page.transform(for: boxType)
            let displayRect = rawBounds.applying(xf).standardized
            let ptW = max(1.0, Double(displayRect.width))
            let ptH = max(1.0, Double(displayRect.height))

            let selBounds = sel.bounds(for: page).applying(xf).standardized
            let leftPct = max(0.0, min(100.0, ((Double(selBounds.minX - displayRect.minX)) / ptW) * 100.0))
            // PDFKit Y is bottom-up; convert to top-down HTML percentage
            let topPct = max(0.0, min(100.0, ((Double(displayRect.maxY - selBounds.maxY)) / ptH) * 100.0))
            let widthPct = max(0.8, min(100.0 - leftPct, (Double(selBounds.width) / ptW) * 100.0))
            let heightPct = max(0.8, min(100.0 - topPct, (Double(selBounds.height) / ptH) * 100.0))

            // Build surrounding snippet from page text
            var snippet = sel.string ?? query
            if let pageStr = page.string, let range = pageStr.range(of: query, options: .caseInsensitive) {
                let sIdx = pageStr.index(range.lowerBound, offsetBy: -28, limitedBy: pageStr.startIndex) ?? pageStr.startIndex
                let eIdx = pageStr.index(range.upperBound, offsetBy: 42, limitedBy: pageStr.endIndex) ?? pageStr.endIndex
                snippet = String(pageStr[sIdx..<eIdx]).replacingOccurrences(of: "\n", with: " ")
            }

            matches.append([
                "page": pageIdx + 1,
                "snippet": snippet,
                "left_pct": (leftPct * 100.0).rounded() / 100.0,
                "top_pct": (topPct * 100.0).rounded() / 100.0,
                "width_pct": (widthPct * 100.0).rounded() / 100.0,
                "height_pct": (heightPct * 100.0).rounded() / 100.0
            ])
        }
    }
    let outObj: [String: Any] = [
        "ok": true,
        "query": query,
        "count": matches.count,
        "matches": matches,
        "backend": "macos-pdfkit"
    ]
    if let data = try? JSONSerialization.data(withJSONObject: outObj, options: []),
       let str = String(data: data, encoding: .utf8) {
        print(str)
    }
    exit(0)
}

let pdfPath = args[1]
let outDir = URL(fileURLWithPath: args[2], isDirectory: true)
let scale = args.count >= 4 ? (Double(args[3]) ?? 2.0) : 2.0

guard let doc = PDFDocument(url: URL(fileURLWithPath: pdfPath)) else {
    fputs("Failed to open PDF: \(pdfPath)\n", stderr)
    exit(2)
}

try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

var pagesMeta: [[String: Any]] = []
let count = doc.pageCount
let colorSpace = CGColorSpaceCreateDeviceRGB()
let pngUTI = "public.png" as CFString

for idx in 0..<count {
    autoreleasepool {
        guard let page = doc.page(at: idx) else { return }

        var boxType: PDFDisplayBox = .cropBox
        var rawBounds = page.bounds(for: .cropBox)
        if rawBounds.width < 1 || rawBounds.height < 1 {
            boxType = .mediaBox
            rawBounds = page.bounds(for: .mediaBox)
        }

        // PDFKit's transform(for:) accounts for both cropBox origin and page.rotation (90/180/270)
        let pageTransform = page.transform(for: boxType)
        let displayRect = rawBounds.applying(pageTransform).standardized
        let ptW = max(1.0, Double(displayRect.width))
        let ptH = max(1.0, Double(displayRect.height))
        let width = max(1, Int((ptW * scale).rounded()))
        let height = max(1, Int((ptH * scale).rounded()))

        guard let cg = CGContext(
            data: nil,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            return
        }

        // Crisp opaque white paper background
        cg.setFillColor(CGColor(colorSpace: colorSpace, components: [1, 1, 1, 1])!)
        cg.fill(CGRect(x: 0, y: 0, width: width, height: height))

        cg.interpolationQuality = .high
        cg.setShouldAntialias(true)
        cg.setShouldSmoothFonts(true)

        cg.saveGState()
        cg.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
        // PDFPage.draw(with:to:) already applies cropBox origin offset and page.rotation internally.
        page.draw(with: boxType, to: cg)
        cg.restoreGState()

        guard let cgImage = cg.makeImage() else { return }
        let filename = "page_\(idx + 1).png"
        let outFile = outDir.appendingPathComponent(filename)
        if let dest = CGImageDestinationCreateWithURL(outFile as CFURL, pngUTI, 1, nil) {
            CGImageDestinationAddImage(dest, cgImage, nil)
            if CGImageDestinationFinalize(dest) {
                pagesMeta.append([
                    "page": idx + 1,
                    "file": filename,
                    "width": width,
                    "height": height,
                    "pt_width": (ptW * 100.0).rounded() / 100.0,
                    "pt_height": (ptH * 100.0).rounded() / 100.0,
                    "scale": scale
                ])
            }
        }
    }
}

let result: [String: Any] = [
    "page_count": pagesMeta.count,
    "pages": pagesMeta,
    "renderer": "macos-pdfkit"
]

if let jsonData = try? JSONSerialization.data(withJSONObject: result, options: []),
   let jsonStr = String(data: jsonData, encoding: .utf8) {
    print(jsonStr)
}
