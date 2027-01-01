import Foundation
import PDFKit
import CoreGraphics
import ImageIO

// Native macOS PDFKit -> high-DPI PNG renderer for crisp paginated preview & SyncTeX.
// Usage: pdfrender <input.pdf> <output_dir> [scale=2.0]

let args = CommandLine.arguments
guard args.count >= 3 else {
    fputs("Usage: pdfrender <input.pdf> <output_dir> [scale]\n", stderr)
    exit(1)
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
