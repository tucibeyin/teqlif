import 'dart:async';
import 'package:flutter/material.dart';
import 'package:livekit_client/livekit_client.dart';
import 'package:permission_handler/permission_handler.dart';
import '../core/app_exception.dart';
import '../main.dart' show providerContainer;
import '../models/stream.dart';
import 'stream_service.dart';
import 'background_audio_handler.dart';
import 'listing_video_manager.dart';

enum SessionState {
  none,
  connected,    // Sadece handshake (video/audio yok)
  prefetched,   // Video var, Audio yok (±1)
  active        // Video ve Audio var (0)
}

class LiveSession extends ChangeNotifier {
  final int streamId;
  Room? room;
  JoinTokenOut? token;
  EventsListener<RoomEvent>? listener;

  VideoTrack? hostVideoTrack;
  VideoTrack? coHostVideoTrack;
  String? hostParticipantSid;

  LocalVideoTrack? localVideoTrack;

  SessionState state = SessionState.none;
  bool isConnecting = false;
  bool isConnected = false;
  bool streamEnded = false;
  bool isDisposed = false;
  /// true → peek-token ile bağlandı, viewer kaydı henüz oluşturulmadı.
  /// false → joinStream ile bağlandı, viewer DB'ye yazıldı.
  bool isPeeked = false;
  Object? error;

  LiveSession(this.streamId);

  void update() {
    if (!isDisposed) notifyListeners();
  }

  @override
  void dispose() {
    isDisposed = true;
    listener?.dispose();
    room?.disconnect();
    super.dispose();
  }
}

/// TikTok tarzı dikey kaydırmada ±2 mesafesindeki canlı yayınların
/// WebRTC bağlantılarını akıllıca yöneten merkezi servis.
class StreamConnectionManager with WidgetsBindingObserver {
  static final StreamConnectionManager instance = StreamConnectionManager._internal();
  
  StreamConnectionManager._internal() {
    WidgetsBinding.instance.addObserver(this);
  }

  final Map<int, LiveSession> _sessions = {};

  // Her stream için bağımsız bir lock
  final Set<int> _connectionLocks = {};

  // _applyTrackSubscriptions çağrılarını debounce eder.
  // Hızlı ardışık state değişimlerinde (swipe, TrackPublishedEvent) platform
  // channel flood'unu önler — 80ms içinde gelen tüm çağrılar tek bir çağrıya indirilir.
  final Map<int, Timer> _subscriptionDebounceTimers = {};
  final Map<int, int> _reconnectAttempts = {};
  final Map<int, Timer> _reconnectTimers = {};
  static const int _maxViewerReconnectAttempts = 4;

  bool _isCallActive = false;
  
  void setCallActive(bool active) {
    if (_isCallActive == active) return;
    _isCallActive = active;
    debugPrint('[LIVE_SCREEN_CALL][${DateTime.now().toIso8601String()}] StreamConnectionManager setCallActive: $_isCallActive');
    for (final session in _sessions.values) {
      _scheduleTrackSubscriptions(session);
    }
  }

  @override
  void didHaveMemoryPressure() {
    debugPrint('[StreamConnectionManager][${DateTime.now().toIso8601String()}] LOW MEMORY WARNING — deactivating non-active sessions');
    for (final id in _sessions.keys.toList()) {
      if (id != _currentActiveStreamId) {
        _deactivateSession(id);
      }
    }
    if (_currentActiveStreamId == -1) {
      ListingVideoManager.instance.disposeAll();
    }
    // Image cache OS uyarısında en ucuz atılabilecek bellektir.
    PaintingBinding.instance.imageCache.clear();
    PaintingBinding.instance.imageCache.clearLiveImages();
  }

  int _currentActiveStreamId = -1;
  bool _isBackground = false;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused || state == AppLifecycleState.inactive || state == AppLifecycleState.hidden) {
      if (!_isBackground) {
        _isBackground = true;
        _handleBackgroundTransition();
      }
    } else if (state == AppLifecycleState.resumed) {
      if (_isBackground) {
        _isBackground = false;
        _handleForegroundTransition();
      }
    }
  }

  void _handleBackgroundTransition() {
    if (_currentActiveStreamId != -1) {
      final session = _sessions[_currentActiveStreamId];
      if (session != null && session.isConnected) {
        bgAudioHandler.startService(
          session.streamId,
          session.token?.title ?? 'Canlı Yayın',
          session.token?.hostUsername ?? 'Yayıncı'
        );
        _scheduleTrackSubscriptions(session);
      }
    }
  }

  void _handleForegroundTransition() {
    bgAudioHandler.stopService();
    if (_currentActiveStreamId != -1) {
      final session = _sessions[_currentActiveStreamId];
      if (session != null && session.isConnected) {
        _scheduleTrackSubscriptions(session);
      }
    }
  }

  LiveSession getSession(int streamId) {
    return _sessions.putIfAbsent(streamId, () => LiveSession(streamId));
  }

  /// Ekran açılmadan hemen önce erken bağlantı başlatır.
  void prefetchForImmediateJoin(int streamId) {
    updateViewport(activeStreamId: streamId, nextStreamIds: {}, farStreamIds: {});
  }

  /// Swipe threshold geçildiğinde hedef yayını anında prefetch'e alır.
  /// Zaten bağlıysa no-op; bağlantı başlamışsa no-op.
  void prefetchNow(int streamId) {
    final session = getSession(streamId);
    if (session.isConnected || session.isConnecting) return;
    _setSessionState(streamId, SessionState.prefetched);
  }

  /// PageView kaydırıldıkça (veya feed yenilendikçe) çağrılır.
  /// activeStreamId: Ekranda olan yayın (-1 ise hiçbir yayın ekranda değil)
  /// nextStreamIds: Yukarı ve aşağı yönde ±1 mesafedeki yayınlar
  /// farStreamIds: Yukarı ve aşağı yönde ±2 mesafedeki yayınlar
  Future<void> updateViewport({
    required int activeStreamId,
    required Set<int> nextStreamIds,
    required Set<int> farStreamIds,
  }) async {
    _currentActiveStreamId = activeStreamId;

    // Listing sayfası aktifken (activeStreamId == -1) tüm WebRTC session'larını
    // tamamen kapat. ExoPlayer ile eş zamanlı çalışan video decoder OOM'a yol açar;
    // stream'e dönüldüğünde 1-2 sn yeniden bağlantı yaşanır ama crash olmaz.
    if (activeStreamId == -1) {
      for (final id in _sessions.keys.toList()) {
        _deactivateSession(id);
      }
      return;
    }

    final toKeep = {activeStreamId, ...nextStreamIds, ...farStreamIds};
    toKeep.remove(-1);

    // 1. Görüş alanından çıkan yayınları temizle (Dispose etme, sadece bağlantıyı kopar)
    final toRemove = _sessions.keys.where((id) => !toKeep.contains(id)).toList();
    for (final id in toRemove) {
      _deactivateSession(id);
    }

    // 2. ±2 (Uzak) yayınlar -> Sadece handshake (bağlan ama track indirme)
    for (final id in farStreamIds) {
      if (id == activeStreamId || nextStreamIds.contains(id) || id == -1) continue;
      _setSessionState(id, SessionState.connected);
    }

    // 3. ±1 (Yakın) yayınlar -> Prefetch (Video indir, Audio kapalı)
    for (final id in nextStreamIds) {
      if (id == activeStreamId || id == -1) continue;
      _setSessionState(id, SessionState.prefetched);
    }

    // 4. Ekranda olan (Aktif) yayın -> Active (Video ve Audio indir)
    _setSessionState(activeStreamId, SessionState.active);
  }

  Future<void> _setSessionState(int id, SessionState targetState) async {
    final session = getSession(id);

    if (session.state == targetState) {
      if (targetState != SessionState.none && !session.isConnected && !_connectionLocks.contains(id)) {
        _connectRoom(session);
      }
      return;
    }

    session.state = targetState;

    if (!session.isConnected && !_connectionLocks.contains(id)) {
      _connectRoom(session);
    } else if (session.isConnected) {
      // Peek bağlantısı aktif oldu → arka planda viewer kaydını oluştur
      if (targetState == SessionState.active && session.isPeeked) {
        _upgradeToFullJoin(session);
      }
      _scheduleTrackSubscriptions(session);
    }
  }

  /// Peek bağlantısını gerçek join'e yükseltir: DB'ye viewer kaydı yazar.
  /// Görünür gecikme olmaz — bağlantı zaten kurulu, token arka planda alınır.
  void _upgradeToFullJoin(LiveSession session) {
    providerContainer
        .read(streamServiceProvider)
        .joinStream(session.streamId)
        .then((freshToken) {
          if (!session.isDisposed) {
            session.token = freshToken;
            session.isPeeked = false;
          }
        })
        .catchError((_) {
          // Soft fail: bağlantı zaten var, viewer kaydı oluşturulamadı.
          // Yayın bitene kadar tekrar deneme gerekmez.
        });
  }

  Future<void> _connectRoom(LiveSession session) async {
    if (_connectionLocks.contains(session.streamId)) return;
    _connectionLocks.add(session.streamId);
    session.isConnecting = true;
    session.update();

    try {
      // Aktif olmayan yayınlar peek-token ile bağlanır (viewer kaydı yok).
      // Yalnızca active state gerçek join yaparak viewer kaydını oluşturur.
      final bool usePeek = session.state != SessionState.active;
      final token = usePeek
          ? await providerContainer.read(streamServiceProvider).peekStream(session.streamId)
          : await providerContainer.read(streamServiceProvider).joinStream(session.streamId);
      session.isPeeked = usePeek;

      final room = Room(
        roomOptions: RoomOptions(
          adaptiveStream: true,
          defaultVideoPublishOptions: VideoPublishOptions(
            simulcast: true,
            videoSimulcastLayers: [
              VideoParametersPresets.h360_169,
              VideoParametersPresets.h540_169,
            ],
            videoEncoding: const VideoEncoding(
              maxBitrate: 1700000,
              maxFramerate: 30,
            ),
            // flutter_webrtc Android toUpperCase() Türkçe locale bug: i→İ. balanced güvenli.
            degradationPreference: DegradationPreference.balanced,
          ),
        ),
      );
      session.listener = room.createListener();
      
      _setupListeners(session);
      
      // autoSubscribe: false ile sadece handshake yapıyoruz
      await room.connect(
        token.livekitUrl,
        token.token,
        connectOptions: const ConnectOptions(autoSubscribe: false),
      );

      // Bağlantı async olarak tamamlandı; bu sürede _deactivateSession çağrılmış
      // olabilir (viewport değişimi). Eğer session artık aktif değilse room'u hemen kapat.
      if (session.state == SessionState.none) {
        room.disconnect();
        return;
      }

      session.room = room;
      session.token = token;
      session.isConnected = true;
      session.isConnecting = false;

      // Bağlandıktan sonra mevcut state'e göre track'leri yönet
      _scheduleTrackSubscriptions(session);
      session.update();
      
    } catch (e) {
      session.isConnecting = false;
      session.error = e;
      session.update();
      debugPrint('[StreamConnectionManager] Connect failed for ${session.streamId}: $e');
      // İlk bağlantı başarısız oldu — aynı backoff mekanizmasıyla retry yap.
      // _scheduleViewerReconnect room != null varsayar; burada _connectRoom'u doğrudan schedule ediyoruz.
      if (session.state != SessionState.none && !session.isDisposed) {
        final attempts = _reconnectAttempts[session.streamId] ?? 0;
        if (attempts < _maxViewerReconnectAttempts) {
          _reconnectAttempts[session.streamId] = attempts + 1;
          final delay = Duration(milliseconds: 500 * (1 << attempts));
          _reconnectTimers[session.streamId]?.cancel();
          _reconnectTimers[session.streamId] = Timer(delay, () {
            if (session.state != SessionState.none && !session.isDisposed) {
              _connectRoom(session);
            }
          });
        }
      }
    } finally {
      _connectionLocks.remove(session.streamId);
    }
  }

  void _scheduleViewerReconnect(LiveSession session) {
    if (session.isDisposed) return;
    final attempts = _reconnectAttempts[session.streamId] ?? 0;
    if (attempts >= _maxViewerReconnectAttempts) {
      session.error = Exception('Bağlantı yeniden kurulamadı');
      session.update();
      return;
    }
    _reconnectAttempts[session.streamId] = attempts + 1;
    final delay = Duration(milliseconds: 500 * (1 << attempts)); // 500ms, 1s, 2s, 4s
    _reconnectTimers[session.streamId]?.cancel();
    _reconnectTimers[session.streamId] =
        Timer(delay, () => _reconnectRoom(session));
  }

  Future<void> _reconnectRoom(LiveSession session) async {
    if (session.isDisposed || session.room == null) return;
    try {
      final freshToken =
          await providerContainer.read(streamServiceProvider).refreshStreamToken(session.streamId);
      await session.room!.connect(
        freshToken.livekitUrl,
        freshToken.token,
        connectOptions: const ConnectOptions(autoSubscribe: false),
      );
      _reconnectAttempts.remove(session.streamId);
      session.isConnected = true;
      _scheduleTrackSubscriptions(session);
      session.update();
    } on AppException catch (e) {
      if (e.code == 'STREAM_ENDED') {
        session.streamEnded = true;
        session.update();
        return;
      }
      _scheduleViewerReconnect(session);
    } catch (_) {
      _scheduleViewerReconnect(session);
    }
  }

  void _setupListeners(LiveSession session) {
    session.listener!.on<TrackPublishedEvent>((e) {
      _scheduleTrackSubscriptions(session);
    });
    session.listener!.on<TrackSubscribedEvent>((e) {
      if (e.track is VideoTrack) {
        final isHost = e.participant.identity == session.token?.hostLivekitIdentity;
        if (isHost) {
          session.hostVideoTrack = e.track as VideoTrack;
          session.hostParticipantSid = e.participant.sid;
        } else {
          session.coHostVideoTrack = e.track as VideoTrack;
        }
        session.update();
      }
    });
    session.listener!.on<TrackUnsubscribedEvent>((e) {
      if (e.track == session.hostVideoTrack) session.hostVideoTrack = null;
      if (e.track == session.coHostVideoTrack) session.coHostVideoTrack = null;
      session.update();
    });
    session.listener!.on<RoomDisconnectedEvent>((e) {
      session.hostVideoTrack = null;
      session.coHostVideoTrack = null;
      session.isConnected = false;
      session.state = SessionState.none;
      session.update();
      if (session.isDisposed) return;
      if (e.reason == DisconnectReason.roomDeleted) {
        // Sunucu odayı sildi → yayın gerçekten bitti.
        // clientInitiated buraya dahil değil: izleyici "Ayrıl" ile çıkınca
        // clientInitiated gelir ama yayın bitmemiştir, tekrar girebilmeli.
        session.streamEnded = true;
        session.update();
        return;
      }
      if (e.reason == DisconnectReason.clientInitiated) {
        // İzleyici/cohost kendi isteğiyle ayrıldı — yayın bitmedi, reconnect gerekmez.
        return;
      }
      _scheduleViewerReconnect(session);
    });
  }

  // Hızlı ardışık çağrıları 80ms debounce ile birleştirir.
  // Swipe sırasında veya birden fazla TrackPublishedEvent geldiğinde
  // platform channel flood'unu önler.
  void _scheduleTrackSubscriptions(LiveSession session) {
    _subscriptionDebounceTimers[session.streamId]?.cancel();
    _subscriptionDebounceTimers[session.streamId] = Timer(
      const Duration(milliseconds: 80),
      () {
        _subscriptionDebounceTimers.remove(session.streamId);
        _applyTrackSubscriptions(session);
      },
    );
  }

  void _applyTrackSubscriptions(LiveSession session) {
    if (!session.isConnected || session.room == null) return;
    
    // Arka planda (Background) video indirme (Veri tasarrufu)
    final wantVideo = (!_isBackground) && (session.state == SessionState.prefetched || session.state == SessionState.active);
    final wantAudio = session.state == SessionState.active && !_isCallActive;
    
    final participants = session.room!.remoteParticipants;
    debugPrint('[LIVE_SCREEN_CALL][${DateTime.now().toIso8601String()}] _applyTrackSubscriptions for stream: ${session.streamId} | wantVideo: $wantVideo | wantAudio: $wantAudio | isCallActive: $_isCallActive | participants: ${participants.length}');

    for (final p in participants.values) {
      debugPrint('[LIVE_SCREEN_CALL] participant=${p.identity} videos=${p.videoTrackPublications.length} audios=${p.audioTrackPublications.length}');
      for (final pub in p.videoTrackPublications) {
        if (wantVideo && !pub.subscribed) {
          debugPrint('[LIVE_SCREEN_CALL] subscribing video sid=${pub.sid}');
          pub.subscribe();
        }
        if (!wantVideo && pub.subscribed) pub.unsubscribe();
      }
      for (final pub in p.audioTrackPublications) {
        if (wantAudio && !pub.subscribed) {
          debugPrint('[LIVE_SCREEN_CALL] subscribing audio sid=${pub.sid}');
          pub.subscribe();
        }
        if (!wantAudio && pub.subscribed) pub.unsubscribe();
      }
    }
  }

  void _deactivateSession(int id) {
    final session = _sessions[id];
    if (session != null) {
      debugPrint('[${DateTime.now().toString()}] [EVENT: PIP_DEBUG] Deactivating stream: $id');

      // Bekleyen debounce timer'ını iptal et — geç gelen _applyTrackSubscriptions
      // çağrısının zaten null olan room üzerinde işlem yapmasını önler.
      _subscriptionDebounceTimers[id]?.cancel();
      _subscriptionDebounceTimers.remove(id);

      session.state = SessionState.none;
      if (session.isConnected) {
        providerContainer.read(streamServiceProvider).leaveStream(id).catchError((_) {});
      }
      session.isConnected = false;
      session.isConnecting = false;
      session.listener?.dispose();
      session.listener = null;

      // room önce null'lanır, sonra disconnect çağrılır.
      // Böylece disconnect'in tetiklediği LiveKit event'ları (RoomDisconnectedEvent vb.)
      // _applyTrackSubscriptions'a ulaştığında room == null olduğundan hiçbir
      // platform channel çağrısı yapılmaz — ANR kaynağı olan geç event flood'u kesilir.
      final room = session.room;
      session.room = null;
      session.hostVideoTrack = null;
      session.coHostVideoTrack = null;
      session.hostParticipantSid = null;
      session.update();
      room?.disconnect();
    }
  }

  void _disconnect(int id) {
    _subscriptionDebounceTimers[id]?.cancel();
    _subscriptionDebounceTimers.remove(id);
    _reconnectTimers[id]?.cancel();
    _reconnectTimers.remove(id);
    _reconnectAttempts.remove(id);
    final session = _sessions.remove(id);
    if (session != null) {
      debugPrint('[${DateTime.now().toString()}] [EVENT: PIP_DEBUG] Disconnecting stream: $id');
      session.state = SessionState.none;
      if (session.isConnected) {
        providerContainer.read(streamServiceProvider).leaveStream(id).catchError((_) {});
      }
      session.dispose();
    }
  }

  /// T-HC-04: Kamera ve mikrofon izinlerini önce kontrol et; reddedilirse hata fırlat.
  /// V1.7: İzleyici relay node'undaysa (newToken URL/room farklı) disconnect+reconnect yapılır.
  /// Caller (_acceptCoHostInvite) bu exception'ı yakalamalı ve kullanıcıya göstermeli.
  Future<void> upgradeToCoHost(int streamId, StreamTokenOut newToken) async {
    final session = getSession(streamId);

    final camStatus = await Permission.camera.request();
    final micStatus = await Permission.microphone.request();
    if (!camStatus.isGranted || !micStatus.isGranted) {
      final permanent = camStatus.isPermanentlyDenied || micStatus.isPermanentlyDenied;
      throw CoHostPermissionException(permanentlyDenied: permanent);
    }

    if (_connectionLocks.contains(streamId)) return;
    _connectionLocks.add(streamId);

    try {
      // Relay → source geçişi: URL veya room farklıysa full disconnect + reconnect
      final currentUrl  = session.token?.livekitUrl ?? '';
      final currentRoom = session.token?.roomName ?? '';
      final needsReconnect = session.room == null
          || newToken.livekitUrl != currentUrl
          || newToken.roomName  != currentRoom;

      if (needsReconnect) {
        // Eski bağlantıyı temizle
        session.listener?.dispose();
        session.listener = null;
        final oldRoom = session.room;
        session.room = null;
        session.hostVideoTrack   = null;
        session.coHostVideoTrack = null;
        session.hostParticipantSid = null;
        session.localVideoTrack  = null;
        session.isConnected = false;
        session.update();
        oldRoom?.disconnect();

        // Yeni source node'a bağlan (token zaten can_publish=true)
        final room = Room(roomOptions: const RoomOptions(adaptiveStream: true, dynacast: false));
        session.listener = room.createListener();
        _setupListeners(session);
        await room.connect(newToken.livekitUrl, newToken.token);
        session.room = room;
        // Token alanlarını source node değerleriyle güncelle
        if (session.token != null) {
          session.token = JoinTokenOut(
            streamId:            session.token!.streamId,
            roomName:            newToken.roomName,
            livekitUrl:          newToken.livekitUrl,
            token:               newToken.token,
            title:               session.token!.title,
            category:            session.token!.category,
            hostUsername:        session.token!.hostUsername,
            hostLivekitIdentity: session.token!.hostLivekitIdentity,
          );
        }
        session.isConnected = true;
      }

      await session.room!.localParticipant?.setCameraEnabled(true);
      await session.room!.localParticipant?.setMicrophoneEnabled(true);

      final pub = session.room!.localParticipant?.videoTrackPublications.firstOrNull;
      if (pub?.track is LocalVideoTrack) {
        session.localVideoTrack = pub!.track as LocalVideoTrack;
      }
      session.update();
    } catch (e) {
      debugPrint('[StreamConnectionManager] upgradeToCoHost failed: $e');
      rethrow;
    } finally {
      _connectionLocks.remove(streamId);
    }
  }

  Future<void> downgradeFromCoHost(int streamId) async {
    final session = getSession(streamId);
    if (session.room == null) return;
    try {
      await session.room!.localParticipant?.setCameraEnabled(false);
      await session.room!.localParticipant?.setMicrophoneEnabled(false);
      session.localVideoTrack = null;
      session.update();
    } catch (e) {
      debugPrint('[StreamConnectionManager] downgradeFromCoHost failed: $e');
    }
  }


  
  void clearViewport({int? excludeStreamId}) {
    debugPrint('[${DateTime.now().toString()}] [EVENT: PIP_DEBUG] clearViewport called. excludeStreamId: $excludeStreamId');
    for (final id in _sessions.keys.toList()) {
      if (id == excludeStreamId) {
        debugPrint('[${DateTime.now().toString()}] [EVENT: PIP_DEBUG] clearViewport skipping excluded stream: $id');
        continue;
      }
      _disconnect(id);
    }
    _currentActiveStreamId = excludeStreamId ?? -1;
    if (_currentActiveStreamId == -1 && _isBackground) {
      bgAudioHandler.stopService();
    }
  }

  void dispose() {
    for (final timer in _subscriptionDebounceTimers.values) {
      timer.cancel();
    }
    _subscriptionDebounceTimers.clear();
    for (final timer in _reconnectTimers.values) {
      timer.cancel();
    }
    _reconnectTimers.clear();
    _reconnectAttempts.clear();
    clearViewport();
  }
}

/// Co-host yükseltmesinde kamera/mikrofon izni yokken fırlatılır.
class CoHostPermissionException implements Exception {
  final bool permanentlyDenied;
  const CoHostPermissionException({required this.permanentlyDenied});
}
