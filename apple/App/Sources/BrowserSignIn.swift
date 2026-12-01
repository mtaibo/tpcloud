import AuthenticationServices
import SwiftUI

/// Shows the network's sign-in page in the system's browser sheet, where passkeys (iCloud
/// Keychain, a password manager, a security key) work on any network, whatever its domain: an app
/// can only use passkeys natively for domains listed in its entitlements at build time.
/// The page shares Safari's sign-ins, so a browser already signed in only has to approve.
@MainActor
final class BrowserSignInSheet: NSObject, ASWebAuthenticationPresentationContextProviding {
    private var session: ASWebAuthenticationSession?

    /// `onClose` runs when the person closes the sheet themselves.
    func show(_ url: URL, onClose: @escaping @MainActor () -> Void) {
        close()
        // The page never calls the app back: the app learns of the approval by asking the
        // server, then closes the sheet itself.
        let session = ASWebAuthenticationSession(url: url, callback: .customScheme("tpcloud")) { _, _ in
            Task { @MainActor in onClose() }
        }
        session.presentationContextProvider = self
        session.prefersEphemeralWebBrowserSession = false
        self.session = session
        session.start()
    }

    func close() {
        let open = session
        session = nil
        open?.cancel()
    }

    nonisolated func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        MainActor.assumeIsolated {
            #if os(macOS)
            NSApp.keyWindow ?? NSApp.windows.first ?? ASPresentationAnchor()
            #else
            UIApplication.shared.connectedScenes
                .compactMap { ($0 as? UIWindowScene)?.keyWindow }
                .first ?? ASPresentationAnchor()
            #endif
        }
    }
}
