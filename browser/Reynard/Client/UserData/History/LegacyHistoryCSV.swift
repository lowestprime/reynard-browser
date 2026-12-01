// Imports the June fork's Title, URL, Last Visited CSV using the current
// transactional history importer. Exports are streamed without loading all visits.
import Darwin
import Foundation

enum LegacyHistoryCSV {
    static let fileName = "Reynard-History.csv"

    static func importHistory(from fileURL: URL) async throws -> HistoryImportReport {
        let conversion = Task.detached(priority: .userInitiated) {
            try convertToHistoryJSON(fileURL)
        }
        let (temporaryURL, invalidRows) = try await withTaskCancellationHandler {
            try await conversion.value
        } onCancel: {
            conversion.cancel()
        }
        defer { try? FileManager.default.removeItem(at: temporaryURL) }
        try Task.checkCancellation()
        let result = try await SafariHistoryImporter.importHistory(from: temporaryURL, nearDuplicateToleranceSeconds: 0)
        return HistoryImportReport(
            format: result.format,
            importedRecordCount: result.importedRecordCount,
            duplicateRecordCount: result.duplicateRecordCount,
            invalidRecordCount: result.invalidRecordCount + invalidRows,
            recordsWithDiscardedDetails: result.recordsWithDiscardedDetails
        )
    }

    static func exportHistory(to fileURL: URL) async throws -> Int {
        guard fileURL.isFileURL, !fileURL.path.contains("\0") else {
            throw CocoaError(.fileWriteInvalidFileName)
        }
        _ = HistoryStore.shared
        let databaseURL = try HistoryDataStorage.databaseURL()
        let cancellation = UserDataCancellation()
        let task = Task.detached(priority: .userInitiated) {
            let hasAccess = fileURL.startAccessingSecurityScopedResource()
            defer { if hasAccess { fileURL.stopAccessingSecurityScopedResource() } }
            let temporaryURL = fileURL.deletingLastPathComponent()
                .appendingPathComponent(".\(UUID().uuidString).csv")
            defer { try? FileManager.default.removeItem(at: temporaryURL) }
            let writer = try UserDataFileWriter(fileURL: temporaryURL)
            try writer.append(Data("\"Title\",\"URL\",\"Last Visited\",\"Is Redirect Source\",\"Timestamp\"\r\n".utf8))
            let formatter = ISO8601DateFormatter()
            formatter.formatOptions = [.withInternetDateTime]
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
            let storage = try HistoryDataStorage(databaseURL: databaseURL, cancellation: cancellation)
            var count = 0
            try storage.enumerateVisits { record in
                guard let micros = Int64(exactly: (record.timestamp * 1_000_000).rounded()) else {
                    throw HistoryDataError.invalidStoredTimestamp
                }
                var seconds = micros / 1_000_000
                var fraction = micros % 1_000_000
                if fraction < 0 { seconds -= 1; fraction += 1_000_000 }
                let whole = formatter.string(from: Date(timeIntervalSince1970: Double(seconds)))
                let timestamp = String(whole.dropLast()) + String(format: ".%06lldZ", fraction)
                let row = [record.title, record.url, timestamp, String(record.isRedirectSource), String(record.timestamp)].map { value in
                    "\"" + value.replacingOccurrences(of: "\"", with: "\"\"") + "\""
                }.joined(separator: ",") + "\r\n"
                try writer.append(Data(row.utf8))
                count += 1
            }
            try writer.finish()
            try Task.checkCancellation()
            guard rename(temporaryURL.path, fileURL.path) == 0 else {
                throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
            }
            return count
        }
        return try await withTaskCancellationHandler {
            try await task.value
        } onCancel: {
            cancellation.cancel()
            task.cancel()
        }
    }

    nonisolated private static func convertToHistoryJSON(_ fileURL: URL) throws -> (URL, Int) {
        let temporaryURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("LegacyHistory-\(UUID().uuidString).json")
        var complete = false
        defer { if !complete { try? FileManager.default.removeItem(at: temporaryURL) } }
        let writer = try UserDataFileWriter(fileURL: temporaryURL)
        try writer.append(Data("{\"metadata\":{\"browser_name\":\"Reynard\",\"data_type\":\"history\",\"schema_version\":1},\"history\":[".utf8))
        let wholeSeconds = ISO8601DateFormatter()
        wholeSeconds.formatOptions = [.withInternetDateTime]
        var isFirstRow = true
        var hasRecords = false
        var invalid = 0
        var titleIndex = 0, urlIndex = 1, dateIndex = 2
        var redirectIndex: Int?, timestampIndex: Int?
        try LegacyHistoryCSVReader.read(fileURL) { fields in
            if fields.allSatisfy({ $0.isEmpty }) { return }
            if isFirstRow {
                isFirstRow = false
                let header = fields.map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
                if let index = header.firstIndex(of: "url"), let title = header.firstIndex(of: "title") {
                    urlIndex = index
                    titleIndex = title
                    dateIndex = header.firstIndex(of: "last visited") ?? 2
                    redirectIndex = header.firstIndex(of: "is redirect source")
                    timestampIndex = header.firstIndex(of: "timestamp")
                    return
                }
            }
            guard fields.indices.contains(urlIndex), fields.indices.contains(titleIndex),
                  let url = URL(string: fields[urlIndex].trimmingCharacters(in: .whitespacesAndNewlines)),
                  let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme),
                  let host = url.host, !host.isEmpty, !url.absoluteString.contains("\0") else {
                invalid += 1; return
            }
            let dateText = fields.indices.contains(dateIndex)
                ? fields[dateIndex].trimmingCharacters(in: .whitespacesAndNewlines) : ""
            let micros = dateText.isEmpty
                ? Int64(exactly: (Date().timeIntervalSince1970 * 1_000_000).rounded())
                : LegacyHistoryCSVTimestamp.microseconds(from: dateText, formatter: wholeSeconds)
            guard let micros else { invalid += 1; return }
            let rawTimestamp = timestampIndex.flatMap { fields.indices.contains($0) ? fields[$0] : nil } ?? ""
            let timestamp = rawTimestamp.isEmpty ? Double(micros) / 1_000_000 : Double(rawTimestamp)
            guard let timestamp, timestamp.isFinite,
                  Int64(exactly: (timestamp * 1_000_000).rounded()) == micros else {
                invalid += 1; return
            }
            let redirectText = redirectIndex.flatMap { fields.indices.contains($0) ? fields[$0].lowercased() : nil } ?? "false"
            guard ["true", "false", "1", "0", ""].contains(redirectText) else { invalid += 1; return }
            let title = fields[titleIndex]
            let record: [String: Any] = [
                "title": title,
                "url": fields[urlIndex].trimmingCharacters(in: .whitespacesAndNewlines),
                "time_usec": micros,
                "visit_count": 1,
                "visit_details": [
                    "version": 1,
                    "timestamp": String(timestamp),
                    "is_redirect_source": redirectText == "true" || redirectText == "1",
                ] as [String: Any],
            ]
            if hasRecords { try writer.append([UInt8(0x2C)]) }
            try writer.append(JSONSerialization.data(withJSONObject: record, options: [.sortedKeys]))
            hasRecords = true
        }
        try writer.append(Data("]}".utf8))
        try writer.finish()
        complete = true
        return (temporaryURL, invalid)
    }
}

// Parse fractional seconds explicitly: Foundation's ISO date formatter must not
// round distinct visits to the same millisecond before duplicate detection.
nonisolated enum LegacyHistoryCSVTimestamp {
    static func microseconds(from text: String, formatter: ISO8601DateFormatter) -> Int64? {
        let pieces = text.split(separator: ".", maxSplits: 1, omittingEmptySubsequences: false)
        let wholeText: String
        var fractionalMicros: Int64 = 0
        if pieces.count == 2 {
            let digits = pieces[1].prefix { $0 >= "0" && $0 <= "9" }
            guard (1...9).contains(digits.count) else { return nil }
            let zone = pieces[1].dropFirst(digits.count)
            wholeText = String(pieces[0]) + String(zone)
            let precision = String(digits.prefix(6)).padding(toLength: 6, withPad: "0", startingAt: 0)
            guard let fraction = Int64(precision) else { return nil }
            fractionalMicros = fraction
            if digits.count > 6, digits[digits.index(digits.startIndex, offsetBy: 6)] >= "5" {
                fractionalMicros += 1
            }
        } else {
            wholeText = text
        }
        guard let date = formatter.date(from: wholeText),
              let secondsMicros = Int64(exactly: (date.timeIntervalSince1970 * 1_000_000).rounded()) else {
            return nil
        }
        let result = secondsMicros.addingReportingOverflow(fractionalMicros)
        return result.overflow ? nil : result.partialValue
    }
}

// Byte-wise CSV parsing handles escaped quotes, embedded newlines and UTF-8
// without splitting a character across stream chunks. Invalid quoting fails
// before any database transaction begins.
nonisolated enum LegacyHistoryCSVReader {
    static func read(_ fileURL: URL, onRow: ([String]) throws -> Void) throws {
        guard let stream = InputStream(url: fileURL) else { throw CocoaError(.fileReadUnknown) }
        stream.open()
        defer { stream.close() }
        let chunkSize = 65_536
        var buffer = [UInt8](repeating: 0, count: chunkSize)
        var firstChunk = true
        var field = Data(), row: [String] = []
        var quoted = false, closedQuote = false, skipLineFeed = false, firstField = true
        var afterQuoteWhitespace = false
        func finishField() throws {
            guard var value = String(data: field, encoding: .utf8) ?? String(data: field, encoding: .isoLatin1) else {
                throw CocoaError(.fileReadInapplicableStringEncoding)
            }
            if firstField, value.hasPrefix("\u{FEFF}") { value.removeFirst() }
            firstField = false
            row.append(value)
            field.removeAll(keepingCapacity: true)
            closedQuote = false
            afterQuoteWhitespace = false
        }
        func finishRow() throws {
            try finishField()
            try onRow(row)
            row.removeAll(keepingCapacity: true)
        }
        while true {
            try Task.checkCancellation()
            let size = stream.read(&buffer, maxLength: chunkSize)
            if size < 0 { throw stream.streamError ?? CocoaError(.fileReadUnknown) }
            if size == 0 { break }
            let start = firstChunk && size >= 3 && Array(buffer.prefix(3)) == [0xEF, 0xBB, 0xBF] ? 3 : 0
            firstChunk = false
            for byte in buffer[start..<size] {
                if skipLineFeed {
                    skipLineFeed = false
                    if byte == 0x0A { continue }
                }
                if quoted {
                    if byte == 0x22 { quoted = false; closedQuote = true }
                    else { field.append(byte) }
                } else if byte == 0x22 {
                    if closedQuote {
                        guard !afterQuoteWhitespace else { throw CocoaError(.fileReadCorruptFile) }
                        field.append(byte); quoted = true; closedQuote = false
                    }
                    else if field.isEmpty { quoted = true }
                    else { throw CocoaError(.fileReadCorruptFile) }
                } else if byte == 0x2C {
                    try finishField()
                } else if byte == 0x0A || byte == 0x0D {
                    try finishRow()
                    skipLineFeed = byte == 0x0D
                } else if closedQuote {
                    guard byte == 0x20 || byte == 0x09 else { throw CocoaError(.fileReadCorruptFile) }
                    afterQuoteWhitespace = true
                } else {
                    field.append(byte)
                }
            }
        }
        guard !quoted else { throw CocoaError(.fileReadCorruptFile) }
        if !field.isEmpty || !row.isEmpty || closedQuote { try finishRow() }
    }
}
