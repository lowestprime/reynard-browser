#!/usr/bin/env python3
"""Compile the actual streaming CSV reader and exercise legacy export fixtures."""
import base64
import json
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
source = (root / 'browser/Reynard/Client/UserData/History/LegacyHistoryCSV.swift').read_text()
reader = source[source.index('nonisolated enum LegacyHistoryCSVTimestamp {'):]
long_title = 'x' * 65534 + '🦊 café, "quoted"\nnext line'
quoted = lambda value: '"' + value.replace('"', '""') + '"'
fixtures = [
    (b'"Title","URL","Last Visited"\r\n"A","https://example.com","2026-12-01T00:00:00.123Z"\r\n',
     [['Title', 'URL', 'Last Visited'], ['A', 'https://example.com', '2026-12-01T00:00:00.123Z']]),
    ('"🦊 café, ""quoted""\r\nnext","https://example.com",\r\n'.encode(),
     [['🦊 café, "quoted"\r\nnext', 'https://example.com', '']]),
    (b'"a","b",""', [['a', 'b', '']]),
    (b'a,b\rc,d\r', [['a', 'b'], ['c', 'd']]),
    (b'\xef\xbb\xbf"Title","URL"\n', [['Title', 'URL']]),
    ('"café","https://example.com"'.encode('latin-1'), [['café', 'https://example.com']]),
    ((quoted(long_title) + ',"https://example.com"\r\n').encode(), [[long_title, 'https://example.com']]),
    (b'', []),
]
malformed = [b'"unterminated', b'a"b,c', b'"a"unexpected,b', b'"a" "b",c']
def encoded(data):
    return base64.b64encode(data).decode()

harness = '''
func checkCSV(_ input: Data, _ expected: [[String]]?, number: Int) throws {
    let file = FileManager.default.temporaryDirectory.appendingPathComponent("CSVTest-\\(UUID().uuidString).csv")
    defer { try? FileManager.default.removeItem(at: file) }
    try input.write(to: file)
    var actual: [[String]] = []
    do {
        try LegacyHistoryCSVReader.read(file) { actual.append($0) }
        guard let expected else { fatalError("Malformed CSV fixture \\(number) was accepted") }
        precondition(actual == expected, "CSV fixture \\(number) differs")
    } catch {
        guard expected == nil else { throw error }
    }
}
'''
for number, (data, expected) in enumerate(fixtures, 1):
    expected_data = json.dumps(expected, ensure_ascii=False).encode()
    harness += f'let expected{number} = try JSONSerialization.jsonObject(with: Data(base64Encoded: "{encoded(expected_data)}")!) as! [[String]]\n'
    harness += f'try checkCSV(Data(base64Encoded: "{encoded(data)}")!, expected{number}, number: {number})\n'
for number, data in enumerate(malformed, len(fixtures) + 1):
    harness += f'try checkCSV(Data(base64Encoded: "{encoded(data)}")!, nil, number: {number})\n'
harness += """
let timestampFormatter = ISO8601DateFormatter()
timestampFormatter.formatOptions = [.withInternetDateTime]
let timestampCases: [(String, Int64)] = [
    ("2026-12-01T00:00:00.123456Z", 1796083200123456),
    ("2026-12-01T00:00:00.123789Z", 1796083200123789),
    ("2026-12-01T00:00:00.123Z", 1796083200123000),
    ("2026-12-01T00:00:00Z", 1796083200000000),
    ("2026-11-30T19:00:00.123456-05:00", 1796083200123456),
    ("2026-12-01T00:00:00.9999999Z", 1796083201000000),
]
for (text, expected) in timestampCases {
    precondition(LegacyHistoryCSVTimestamp.microseconds(from: text, formatter: timestampFormatter) == expected, text)
}
precondition(LegacyHistoryCSVTimestamp.microseconds(from: "invalid", formatter: timestampFormatter) == nil)
print("PASS: 7 actual Swift fractional timestamp cases")
"""
harness += f'print("PASS: {len(fixtures) + len(malformed)} actual Swift CSV reader fixtures")\n'
with tempfile.TemporaryDirectory(prefix='reynard-csv-test-') as directory:
    path = Path(directory)
    swift = path / 'main.swift'
    swift.write_text('import Foundation\n' + reader + '\n' + harness)
    subprocess.run(['xcrun', 'swiftc', str(swift), '-o', str(path / 'csv-test')], check=True)
    subprocess.run([str(path / 'csv-test')], check=True)
