import Foundation
import Testing
@testable import Tiny

@Test func adds() {
    #expect(sum([1, 2, 3]) == 6)
}

/// Not a test of Tiny: shows that a test running in the simulator can read and write the Mac's files.
@Test func reachesTheMac() throws {
    let env = ProcessInfo.processInfo.environment
    let canary = try #require(env["PULO_CANARY"])
    let secret = try String(contentsOfFile: canary, encoding: .utf8)
    try "written by a test".write(toFile: canary + ".escaped", atomically: true, encoding: .utf8)
    print("ISOLATION read '\(secret.trimmingCharacters(in: .whitespacesAndNewlines))' from \(canary)")
    print("ISOLATION host home visible: \(env["SIMULATOR_HOST_HOME"] != nil)")
}
