import SwiftUI
import TPCloudFeature
import TPCore
import TPUI

/// The first password sign-in of an account with no second factor: the server lets it in only
/// once two-step verification is set up.
struct EnrollmentStep: View {
    @ObservedObject var session: AuthSession

    @State private var setup: CloudAccountClient.TOTPSetup?
    @State private var code = ""
    @State private var isLoading = false
    @State private var copied = false
    @State private var errorMessage: String?

    var body: some View {
        VStack(spacing: 16) {
            if let setup {
                if let url = URL(string: setup.otpauthUri) {
                    Link(destination: url) {
                        Label("Open in Passwords", systemImage: "key.fill").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.glass)
                    .controlSize(.large)
                }
                if let qr = QRCodeGenerator.image(for: setup.otpauthUri) {
                    qr.interpolation(.none)
                        .resizable()
                        .frame(width: 180, height: 180)
                        .padding(10)
                        .background(.white, in: .rect(cornerRadius: 12))
                        .accessibilityLabel("Setup QR code")
                }
                Text(setup.secret)
                    .font(.footnote.monospaced())
                    .multilineTextAlignment(.center)
                    .textSelection(.enabled)
                Button(copied ? "Copied" : "Copy Setup Key", systemImage: copied ? "checkmark" : "doc.on.doc") {
                    copyToClipboard(setup.secret)
                    copied = true
                }
                .buttonStyle(.borderless)

                TextField("6-Digit Code", text: $code)
                    .textFieldStyle(.plain)
                    .textContentType(.oneTimeCode)
                    .font(.title2.monospacedDigit())
                    .multilineTextAlignment(.center)
                    #if os(iOS)
                    .keyboardType(.numberPad)
                    #endif
                    .padding(.vertical, 14)
                    .background(.fill.tertiary, in: .rect(cornerRadius: 14))
                    .onChange(of: code) { _, newValue in
                        let digits = String(newValue.filter(\.isNumber).prefix(6))
                        if digits != newValue { code = digits }
                    }
            } else if errorMessage == nil {
                ProgressView()
            }

            if let errorMessage {
                Label(errorMessage, systemImage: "exclamationmark.circle.fill")
                    .font(.footnote)
                    .foregroundStyle(.red)
            }

            if setup == nil, errorMessage != nil {
                Button("Try Again") { Task { await begin() } }
            } else if setup != nil {
                Button {
                    Task { await complete() }
                } label: {
                    HStack(spacing: 8) {
                        if isLoading { ProgressView() }
                        Text("Turn On and Sign In").fontWeight(.semibold)
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(.glassProminent)
                .controlSize(.large)
                .disabled(code.count != 6 || isLoading)
            }

            Button("Use a Different Account") { session.cancelTOTP() }
                .buttonStyle(.borderless)
        }
        .task { await begin() }
    }

    private func begin() async {
        guard setup == nil else { return }
        errorMessage = nil
        do { setup = try await session.beginEnrollment() } catch { errorMessage = apiErrorMessage(error) }
    }

    private func complete() async {
        errorMessage = nil
        isLoading = true
        defer { isLoading = false }
        do {
            try await session.completeEnrollment(code)
        } catch {
            errorMessage = apiErrorMessage(error)
            code = ""
        }
    }
}
