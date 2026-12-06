import Foundation
import PDFKit
import Darwin

// PaperGap Research PDF text helper.
// Usage: pdftext <file.pdf>
// Prints "---PAGE n---" followed by the page text for every page.
// Exit codes: 0 ok, 2 cannot open, 3 encrypted, 4 no extractable text.

let args = CommandLine.arguments
guard args.count == 2 else {
    fputs("usage: pdftext <file.pdf>\n", stderr)
    exit(2)
}

let url = URL(fileURLWithPath: args[1])
guard let document = PDFDocument(url: url) else {
    fputs("cannot open PDF\n", stderr)
    exit(2)
}
if document.isLocked {
    fputs("encrypted PDF\n", stderr)
    exit(3)
}
if document.pageCount <= 0 {
    fputs("PDF has no pages\n", stderr)
    exit(2)
}

var extractedAny = false
for index in 0..<document.pageCount {
    print("---PAGE \(index + 1)---")
    if let page = document.page(at: index), let text = page.string {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !clean.isEmpty {
            extractedAny = true
            print(clean)
        }
    }
}
fflush(stdout)
if !extractedAny {
    fputs("no extractable text layer\n", stderr)
    exit(4)
}
exit(0)
