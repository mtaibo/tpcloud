import SwiftUI
import TPCore
import TPUI
import TPCloudFeature
import TPStoreFeature
import TPHomeFeature
import TPPhotosFeature

private enum AppTab: Hashable {
    case store, photos, home, more
    /// The Mac's sidebar: an album, or Shared, under the library.
    case photoPlace(PhotosClient.Filter)
}

struct RootView: View {
    @ObservedObject var networks: NetworkStore
    @ObservedObject var session: AuthSession
    let accountClient: CloudAccountClient
    let storeClient: StoreClient
    let brainClient: BrainClient
    // Plain references, not @ObservedObject: each feature view observes its own store. Observing
    // them here re-rendered the whole app — every tab — on each photo page that loaded during the
    // background drain and on every Home WebSocket event, which made launch and Photos crawl.
    let homeStore: HomeStore
    let photosClient: PhotosClient
    let photoGalleryStore: PhotoGalleryStore
    let photoSyncStore: PhotoSyncStore
    /// Observed only on the Mac, where the sidebar lists the albums (they change rarely).
    @ObservedObject var photoAlbums: PhotoAlbumsStore
    #if os(iOS)
    let icloudSync: ICloudFolderSyncStore
    #endif

    @Environment(\.scenePhase) private var scenePhase

    /// `-openTab photos` (or home, more) at launch opens that tab, for checking a screen straight away.
    @State private var selectedTab: AppTab = {
        switch UserDefaults.standard.string(forKey: "openTab") {
        case "photos": .photos
        case "home": .home
        case "more": .more
        default: .store
        }
    }()
    @State private var moreResetSignal = 0
    @State private var photosScrollSignal = 0
    /// "Confirm it's you" for changes that need a recent sign-in (share links, two-step, password).
    @StateObject private var identity = IdentityConfirmationModel()

    var body: some View {
        Group {
            switch session.state {
            case .checkingSession:
                ProgressView()
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            case .signedOut, .totpRequired, .enrollmentRequired:
                LoginView(session: session, networks: networks)
            case .signedIn(let profile):
                tabs(for: profile)
            }
        }
        .identityConfirmation(identity)
        .task {
            identity.install()
            // iOS also launches the app in the background (photo uploads, background tasks):
            // Home's socket only opens once the app is in the foreground (see onChange below).
            homeStore.setAppActive(scenePhase == .active)
            await session.restoreIfPossible()
            if case .signedIn = session.state, scenePhase == .active {
                await homeStore.start()
            }
        }
        #if os(macOS)
        // The sidebar's albums, as soon as there's someone signed in.
        .task(id: session.state) {
            if case .signedIn = session.state { await photoAlbums.load() }
        }
        // An album deleted while open: back to the library.
        .onChange(of: photoAlbums.albums) { _, albums in
            if case .photoPlace(.album(let id)) = selectedTab, !albums.contains(where: { $0.id == id }) {
                selectedTab = .photos
            }
        }
        #endif
        // While the app is active in the foreground, Finder / Files locations check for host
        // changes every 30 s. Tied to `scenePhase` so locking/backgrounding cancels the loop
        // immediately instead of waking the File Provider extension during background wakes.
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(30))
                guard !Task.isCancelled else { break }
                FinderLocations.refresh()
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if case .signedIn = session.state {
                homeStore.handleScenePhaseChange(isActive: phase == .active)
            }
            #if os(iOS)
            guard phase == .active else { return }
            FinderLocations.refresh()
            if case .signedIn = session.state {
                HealthSync.shared.sync(reason: "foreground")
            }
            if case .signedIn(let profile) = session.state, icloudSync.autoSyncOnOpen, !icloudSync.folders.isEmpty {
                Task { await icloudSync.syncAll(storeClient: storeClient, rootPath: "users/\(profile.email)") }
            }
            #endif
        }
        .onChange(of: networks.currentID) { _, _ in
            if case .signedIn = session.state {
                Task { await homeStore.restart() }
            }
        }
        .onChange(of: networks.address) { _, _ in
            if case .signedIn = session.state {
                Task { await homeStore.restart() }
            }
        }
        .onChange(of: session.state) { _, newState in
            switch newState {
            case .signedIn(let profile):
                Task { await homeStore.restart() }
                if let network = networks.current {
                    Task { await FinderLocations.signedIn(network, email: profile.email) }
                }
                #if os(iOS)
                PhotoBackgroundUploader.rememberSignedIn(ownerEmail: profile.email)
                PhotoBackupScheduler.scheduleNext()
                Task { await PhotoBackgroundUploader.shared.refill() }
                if icloudSync.autoSyncOnOpen, !icloudSync.folders.isEmpty {
                    Task { await icloudSync.syncAll(storeClient: storeClient, rootPath: "users/\(profile.email)") }
                }
                #endif
            case .signedOut:
                homeStore.stop()
                selectedTab = .store
                #if os(iOS)
                PhotoBackgroundUploader.forgetSignedIn()
                #endif
            case .checkingSession, .totpRequired, .enrollmentRequired:
                break
            }
        }
    }

    private func tabs(for profile: UserProfile) -> some View {
        TabView(selection: tabSelection) {
            Tab("Store", systemImage: "folder", value: AppTab.store) {
                StoreRootView(
                    storeClient: storeClient,
                    rootPath: "users/\(profile.email)"
                )
                .safeAreaInset(edge: .top, spacing: 0) { FinderLocationBanner() }
            }
            #if os(macOS)
            // Like Photos on the Mac: the library, then each album, in the sidebar.
            TabSection("Photos") {
                Tab("Library", systemImage: "photo.on.rectangle", value: AppTab.photos) {
                    gallery(for: profile)
                }
                ForEach(photoAlbums.visible) { album in
                    Tab(album.displayName, systemImage: album.isFavorites ? "heart" : "rectangle.stack", value: AppTab.photoPlace(.album(album.id))) {
                        PhotoAlbumTab(filter: .album(album.id), title: album.displayName, client: photosClient, albums: photoAlbums)
                    }
                }
                Tab("Shared", systemImage: "person.2", value: AppTab.photoPlace(.shared)) {
                    PhotoAlbumTab(filter: .shared, title: "Shared", client: photosClient, albums: photoAlbums)
                }
            }
            #else
            Tab("Photos", systemImage: "photo.on.rectangle", value: AppTab.photos) {
                gallery(for: profile)
            }
            #endif
            if profile.has("home") {
                Tab("Home", systemImage: "house", value: AppTab.home) {
                    HomeRootView(store: homeStore, isAdmin: profile.isAdmin)
                }
            }
            Tab("More", systemImage: "ellipsis", value: AppTab.more) {
                #if os(iOS)
                MoreView(
                    networks: networks,
                    session: session,
                    profile: profile,
                    accountClient: accountClient,
                    storeClient: storeClient,
                    brainClient: brainClient,
                    resetSignal: moreResetSignal,
                    icloudSync: icloudSync
                )
                #else
                MoreView(
                    networks: networks,
                    session: session,
                    profile: profile,
                    accountClient: accountClient,
                    storeClient: storeClient,
                    brainClient: brainClient,
                    resetSignal: moreResetSignal
                )
                #endif
            }
        }
        // A sidebar on iPad and Mac, the bottom tab bar on iPhone.
        .tabViewStyle(.sidebarAdaptable)
        #if os(iOS)
        // The tab bar stays as it is while scrolling: Miguel found the shrinking one odd.
        .tabBarMinimizeBehavior(.never)
        #endif
    }

    private func gallery(for profile: UserProfile) -> some View {
        PhotoGalleryView(
            store: photoGalleryStore,
            syncStore: photoSyncStore,
            client: photosClient,
            ownerEmail: profile.email,
            isAdmin: profile.isAdmin,
            scrollToBottomSignal: photosScrollSignal,
            albums: photoAlbums
        )
    }

    /// Re-selecting the current tab pops it back to its root, like every system app.
    private var tabSelection: Binding<AppTab> {
        Binding(
            get: { selectedTab },
            set: { newValue in
                if newValue == selectedTab {
                    switch newValue {
                    case .more: moreResetSignal += 1
                    // Photos keeps its newest photos at the bottom, so "back to the start" is down.
                    case .photos: photosScrollSignal += 1
                    // Store pops itself back to Browse; resetting it here too raced that pop.
                    case .store, .home, .photoPlace: break
                    }
                }
                selectedTab = newValue
            }
        )
    }
}
