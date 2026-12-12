import FileProvider
import Foundation
import os
import SwiftUI
import TPCore
#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

/// TPCloud's locations in the Finder sidebar (macOS) and the Files app's Locations (iOS):
/// one replicated File Provider domain per network the app is signed in to.
enum FinderLocations {
    private static let log = Logger(subsystem: "com.migueltaibo.tpcloud", category: "FinderLocations")

    /// Signed in: the network's location appears (or stays).
    /// On iOS the extension's `CFBundleDisplayName` is "TPCloud Store", so with one network Files
    /// shows "TPCloud Store" and with multiple networks it qualifies each with `network.name`.
    static func signedIn(_ network: SavedNetwork, email: String) async {
        TPShared.defaults.set(email, forKey: "tpcloud.fileprovider.email.\(network.id)")
        let domain = NSFileProviderDomain(
            identifier: NSFileProviderDomainIdentifier(network.id),
            displayName: network.name
        )
        domain.supportsSyncingTrash = false
        do {
            try await NSFileProviderManager.add(domain)
            refresh()
        } catch {
            log.error("Couldn't add File Provider domain for \(network.id, privacy: .public): \(error.localizedDescription, privacy: .public)")
        }
    }

    /// Signed out or forgotten: its location goes, with what the device had downloaded of it.
    static func remove(_ networkID: String?) async {
        guard let networkID else { return }
        TPShared.defaults.removeObject(forKey: "tpcloud.fileprovider.email.\(networkID)")
        let domains = (try? await NSFileProviderManager.domains()) ?? []
        for domain in domains where domain.identifier.rawValue == networkID {
            try? await NSFileProviderManager.remove(domain)
        }
    }

    /// Locations of networks this app no longer has (removed while it couldn't say so).
    static func keep(only networks: [SavedNetwork]) async {
        let ids = Set(networks.map(\.id))
        for domain in (try? await NSFileProviderManager.domains()) ?? [] where !ids.contains(domain.identifier.rawValue) {
            try? await NSFileProviderManager.remove(domain)
        }
    }

    /// Whether the OS lets the locations run.
    static func isEnabled() async -> Bool {
        let domains = (try? await NSFileProviderManager.domains()) ?? []
        return domains.isEmpty || domains.allSatisfy(\.userEnabled)
    }

    /// Opens the right place to enable the File Provider: System Settings on Mac, Files app on iPhone.
    @MainActor
    static func openSettings() {
        #if os(macOS)
        if let url = URL(string: "x-apple.systempreferences:com.apple.LoginItems-Settings.extension") {
            NSWorkspace.shared.open(url)
        }
        #elseif os(iOS)
        if let url = URL(string: "shareddocuments://") {
            UIApplication.shared.open(url)
        }
        #endif
    }

    /// Asks every location to look for changes on its host.
    static func refresh() {
        Task {
            for domain in (try? await NSFileProviderManager.domains()) ?? [] {
                try? await NSFileProviderManager(for: domain)?.signalEnumerator(for: .workingSet)
            }
        }
    }
}

/// Banner over Store while TPCloud's File Provider location isn't enabled in Finder / Files.
struct FinderLocationBanner: View {
    @Environment(\.scenePhase) private var scenePhase
    @State private var enabled = true
    @State private var dismissed = false

    var body: some View {
        Group {
            if !enabled && !dismissed {
                HStack(spacing: 12) {
                    Image(systemName: "externaldrive.badge.icloud")
                        .font(.title2)
                        .foregroundStyle(.tint)
                    VStack(alignment: .leading, spacing: 2) {
                        #if os(macOS)
                        Text("Show your files in the Finder").font(.headline)
                        Text("Turn on TPCloud under File Providers in System Settings, and your files appear in the Finder's sidebar.")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                        #else
                        Text("Show TPCloud Store in Files").font(.subheadline.weight(.semibold))
                        Text("Open Files → Browse → ••• → Edit and turn on TPCloud Store under Locations.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        #endif
                    }
                    Spacer(minLength: 8)
                    #if os(macOS)
                    Button("Open System Settings") { FinderLocations.openSettings() }
                        .buttonStyle(.glassProminent)
                    #else
                    Button("Open Files") { FinderLocations.openSettings() }
                        .buttonStyle(.glassProminent)
                        .controlSize(.small)
                    #endif
                }
                .padding(14)
                .glassEffect(.regular, in: .rect(cornerRadius: 16))
                .padding([.horizontal, .top], 16)
            }
        }
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            while !Task.isCancelled {
                enabled = await FinderLocations.isEnabled()
                try? await Task.sleep(for: .seconds(enabled ? 30 : 3))
            }
        }
    }
}
