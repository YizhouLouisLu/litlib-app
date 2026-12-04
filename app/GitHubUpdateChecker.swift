import Foundation

struct GitHubUpdateChecker {
    private static let releaseBase = URL(string: "https://github.com/YizhouLouisLu/litlib-app/releases")!
    private static let endpoint = releaseBase.appendingPathComponent("latest")

    struct Release: Equatable {
        let tag: String
        let page: URL
    }

    enum Result: Equatable {
        case available(Release), upToDate, noStableRelease
    }

    enum CheckError: Error {
        case invalidVersion, invalidRedirect, httpStatus(Int)
    }

    private final class NoRedirect: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask,
                        willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                        completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
            completionHandler(nil)
        }
    }

    func check(installedVersion: String) async throws -> Result {
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.urlCache = nil
        config.timeoutIntervalForRequest = 10
        config.timeoutIntervalForResource = 15
        let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        var request = URLRequest(url: Self.endpoint, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "HEAD"
        let (_, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw CheckError.invalidRedirect }
        return try Self.evaluate(status: http.statusCode, location: http.value(forHTTPHeaderField: "Location"),
                                 installedVersion: installedVersion)
    }

    static func evaluate(status: Int, location: String?, installedVersion: String) throws -> Result {
        guard [301, 302, 303, 307, 308].contains(status) else { throw CheckError.httpStatus(status) }
        guard let location, let url = URL(string: location, relativeTo: endpoint)?.absoluteURL,
              url.scheme == "https", url.host?.lowercased() == "github.com",
              url.user == nil, url.password == nil, url.port == nil,
              url.query == nil, url.fragment == nil else { throw CheckError.invalidRedirect }
        let path = releaseBase.path
        if url.path == path || url.path == path + "/" { return .noStableRelease }
        let prefix = path + "/tag/"
        guard url.path.hasPrefix(prefix) else { throw CheckError.invalidRedirect }
        let tag = String(url.path.dropFirst(prefix.count))
        guard tag.range(of: #"^v?[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-[0-9A-Za-z.-]+)?$"#,
                        options: .regularExpression) != nil else { throw CheckError.invalidRedirect }
        if tag.contains("-") { return .noStableRelease }
        guard let installed = version(installedVersion), let remote = version(tag) else {
            throw CheckError.invalidVersion
        }
        guard installed.lexicographicallyPrecedes(remote) else { return .upToDate }
        return .available(Release(tag: tag, page: releaseBase.appendingPathComponent("tag").appendingPathComponent(tag)))
    }

    private static func version(_ text: String) -> [Int]? {
        let raw = text.hasPrefix("v") ? text.dropFirst() : text[...]
        let parts = raw.split(separator: ".", omittingEmptySubsequences: false)
        guard (2...3).contains(parts.count),
              parts.allSatisfy({ !$0.isEmpty && $0.utf8.allSatisfy { (48...57).contains($0) } }) else { return nil }
        let values = parts.compactMap { Int($0) }
        guard values.count == parts.count else { return nil }
        return values.count == 2 ? values + [0] : values
    }

    static func isDue(lastAttempt: Date?, now: Date = Date()) -> Bool {
        guard let lastAttempt else { return true }
        let elapsed = now.timeIntervalSince(lastAttempt)
        return elapsed < 0 || elapsed >= 86_400
    }
}
