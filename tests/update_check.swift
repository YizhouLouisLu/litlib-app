import Foundation

@main
struct UpdateCheckTests {
    static func expect<T: Equatable>(_ actual: T, _ expected: T, _ message: String) {
        guard actual == expected else {
            print("FAIL: \(message): expected \(expected), got \(actual)")
            exit(1)
        }
    }

    static func release(_ tag: String) -> String { "/YizhouLouisLu/litlib-app/releases/tag/\(tag)" }

    static func main() async throws {
        let update = try GitHubUpdateChecker.evaluate(
            status: 302, location: release("v1.10.0"), installedVersion: "1.9.8")
        switch update {
        case .available(let release):
            expect(release.tag, "v1.10.0", "numeric comparison")
            expect(release.page.absoluteString,
                "https://github.com/YizhouLouisLu/litlib-app/releases/tag/v1.10.0", "pinned release URL")
        default: preconditionFailure("new stable release not detected")
        }
        expect(try GitHubUpdateChecker.evaluate(status: 302, location: release("v1.1.0"), installedVersion: "1.1"),
            .upToDate, "two-component installed version")
        expect(try GitHubUpdateChecker.evaluate(status: 302, location: release("v1.0"), installedVersion: "1.1.2"),
            .upToDate, "no downgrade")
        expect(try GitHubUpdateChecker.evaluate(status: 302, location: release("v3.1.0-beta.1"), installedVersion: "1.1.1"),
            .noStableRelease, "ignore prerelease")
        expect(try GitHubUpdateChecker.evaluate(status: 302, location: "/YizhouLouisLu/litlib-app/releases", installedVersion: "1.1.1"),
            .noStableRelease, "no published release")
        for location in ["https://example.invalid" + release("v1.10.0"),
                         "https://github.com/another-owner/litlib-app/releases/tag/v1.10.0",
                         "https://github.com" + release("v1.10.0?download=1"), release("v9.9/../evil")] {
            do {
                _ = try GitHubUpdateChecker.evaluate(status: 302, location: location, installedVersion: "1.1.1")
                preconditionFailure("untrusted redirect accepted")
            } catch GitHubUpdateChecker.CheckError.invalidRedirect {}
        }
        do {
            _ = try GitHubUpdateChecker.evaluate(status: 429, location: nil, installedVersion: "1.1.1")
            preconditionFailure("rate limit treated as current")
        } catch GitHubUpdateChecker.CheckError.httpStatus(429) {}
        do {
            _ = try GitHubUpdateChecker.evaluate(status: 302, location: nil, installedVersion: "1.1.1")
            preconditionFailure("invalid response accepted")
        } catch GitHubUpdateChecker.CheckError.invalidRedirect {}

        let now = Date(timeIntervalSince1970: 200_000)
        expect(GitHubUpdateChecker.isDue(lastAttempt: nil, now: now), true, "first launch")
        expect(GitHubUpdateChecker.isDue(lastAttempt: now.addingTimeInterval(-86_399), now: now), false, "suppress early automatic retry")
        expect(GitHubUpdateChecker.isDue(lastAttempt: now.addingTimeInterval(-86_400), now: now), true, "check after 24 hours")
        expect(GitHubUpdateChecker.isDue(lastAttempt: now.addingTimeInterval(60), now: now), true, "recover from clock changes")
        print("PASS: version comparison, trusted release URL, release filtering, HTTP errors and 24-hour schedule")
        if CommandLine.arguments.contains("--live") {
            let live = try await GitHubUpdateChecker().check(installedVersion: "0.0.0")
            guard case .available(let release) = live else { preconditionFailure("public release not detected") }
            print("PASS: live GitHub release \(release.tag), \(release.page.absoluteString)")
            expect(try await GitHubUpdateChecker().check(installedVersion: release.tag),
                .upToDate, "live up-to-date path")
        }
    }
}
