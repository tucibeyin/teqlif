import 'dart:ui';
import 'dart:async';
import 'package:flutter/material.dart';
import 'package:cached_network_image/cached_network_image.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import '../services/image_cache_manager.dart';
import 'package:proximity_sensor/proximity_sensor.dart';
import 'package:livekit_client/livekit_client.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:teqlif/core/network/api_client.dart';
import '../services/localization_service.dart';
import '../config/app_colors.dart';
import '../services/call_service.dart';
import '../models/call_participant.dart';
import 'viewmodels/invite_to_call_view_model.dart';
import 'messages_screen.dart';

void _cpLog(String phase, String msg) {
  debugPrint('[CALL_PROCESS][${DateTime.now().toIso8601String()}][$phase] $msg');
}

void _uiLog(String component, String event, String detail) {
  debugPrint('[UI_CALL][$component][${DateTime.now().toIso8601String()}] $event | $detail');
}

class CallScreen extends ConsumerStatefulWidget {
  const CallScreen({super.key});

  @override
  ConsumerState<CallScreen> createState() => _CallScreenState();
}

class _CallScreenState extends ConsumerState<CallScreen> {
  bool _isNear = false;
  bool _hasPopped = false;
  late StreamSubscription<int> _proximitySubscription;
  late final CallService _cs;

  bool _isTogglingMic = false;
  bool _isTogglingCamera = false;

  Future<void> _handleMicToggle() async {
    if (_isTogglingMic) return;
    setState(() => _isTogglingMic = true);
    try {
      await ref.read(callServiceProvider).toggleMute();
      await Future.delayed(const Duration(milliseconds: 500));
    } finally {
      if (mounted) setState(() => _isTogglingMic = false);
    }
  }

  Future<void> _handleCameraToggle() async {
    if (_isTogglingCamera) return;
    setState(() => _isTogglingCamera = true);
    try {
      _cpLog('UI', 'Camera toggle tap | localVideo=${ref.read(callServiceProvider).localVideoEnabled.value}');
      await ref.read(callServiceProvider).toggleCamera();
      await Future.delayed(const Duration(milliseconds: 500));
    } finally {
      if (mounted) setState(() => _isTogglingCamera = false);
    }
  }

  // PiP local video position (left/top from screen origin, lazy-init on first build)
  Offset? _pipPos;

  // Toast for participant joined/left/removed
  String? _toastMessage;
  Timer? _toastTimer;

  bool _isControlsExpanded = true;
  Timer? _autoHideTimer;
  bool _wasVideoMode = false;

  @override
  void initState() {
    super.initState();
    _cs = ref.read(callServiceProvider);
    _cpLog('UI', 'CallScreen initState | callId=${_cs.state.value.callId} status=${_cs.state.value.status.name}');
    _uiLog('CALL_SCREEN', 'OPEN', 'callId=${_cs.state.value.callId} status=${_cs.state.value.status.name}');
    // isCallScreenVisible → CallRouteObserver yönetir (call_route_observer.dart).
    // initState'den set etmek observer'a ihtiyaç bırakmaz ve frame gecikmesi yaratırdı.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _onStateChange();
    });
    _cs.state.addListener(_onStateChange);
    _cs.state.addListener(_onParticipantStateChange);
    // D-7: adapter notifier'ları doğrudan dinle — isSpeaker/video artık CallState'te değil.
    _cs.isSpeaker.addListener(_onAdapterStateChange);
    _cs.localVideoEnabled.addListener(_onAdapterStateChange);
    _cs.remoteVideoEnabled.addListener(_onAdapterStateChange);
    _proximitySubscription = ProximitySensor.events.listen((int event) {
      if (mounted) {
        final isNear = event > 0;
        if (isNear != _isNear) {
          _cpLog('HW', 'proximitySensor CHANGED | isNear=$isNear → screen ${isNear ? "BLACKOUT (ear-mode)" : "RESTORE (away-from-ear)"}');
        }
        setState(() {
          _isNear = isNear;
        });
      }
    });
  }

  void _startAutoHideTimer() {
    _autoHideTimer?.cancel();
    _autoHideTimer = Timer(const Duration(seconds: 4), () {
      if (mounted && _isControlsExpanded) setState(() => _isControlsExpanded = false);
    });
  }

  void _cancelAutoHideTimer() {
    _autoHideTimer?.cancel();
    _autoHideTimer = null;
  }

  void _toggleControls() {
    setState(() => _isControlsExpanded = !_isControlsExpanded);
    if (_isControlsExpanded) {
      _startAutoHideTimer();
    } else {
      _cancelAutoHideTimer();
    }
  }

  void _onAdapterStateChange() {
    if (mounted) setState(() {});
  }

  void _onStateChange() {
    final s = ref.read(callServiceProvider).state.value.status;
    final isVideoNow = ref.read(callServiceProvider).remoteVideoEnabled.value &&
        s == CallStatus.active;
    if (isVideoNow && !_wasVideoMode) {
      _wasVideoMode = true;
      _startAutoHideTimer();
    } else if (!isVideoNow && _wasVideoMode) {
      _wasVideoMode = false;
      _cancelAutoHideTimer();
      if (!_isControlsExpanded && mounted) setState(() => _isControlsExpanded = true);
    }
    // elapsed artık CallState'te değil — ayrı notifier'da. _onStateChange'de kullanılmaz.
    final acceptedAt = ref.read(callServiceProvider).state.value.acceptedAt;
    _cpLog('UI', 'CallScreen._onStateChange | status=${s.name} hasActiveCall=${ref.read(callServiceProvider).hasActiveCall} hasPopped=$_hasPopped');
    _uiLog('CALL_SCREEN', 'STATUS_CHANGE', 'callId=${ref.read(callServiceProvider).state.value.callId} status=${s.name}');
    if (s == CallStatus.active && ref.read(callServiceProvider).elapsed.value == Duration.zero) {
      final nowUtc = DateTime.now().toUtc();
      _cpLog('TIMER', 'CallScreen: first CONNECTED state | acceptedAt=${acceptedAt?.toIso8601String() ?? "NULL"} elapsedNotifier=${ref.read(callServiceProvider).elapsed.value.inMilliseconds}ms nowUtc=${nowUtc.toIso8601String()}');
      _uiLog('CALL_SCREEN', 'CONNECTED', 'callId=${ref.read(callServiceProvider).state.value.callId} acceptedAt=${acceptedAt?.toIso8601String() ?? "NULL"}');
    }
    if (!ref.read(callServiceProvider).hasActiveCall && mounted && !_hasPopped) {
      final endReason = ref.read(callServiceProvider).state.value.endReason;
      final isNamedEnd = endReason == EndReason.rejected ||
          endReason == EndReason.missed ||
          endReason == EndReason.busy ||
          endReason == EndReason.noAnswer ||
          endReason == EndReason.unreachable;
      if (s == CallStatus.ended && isNamedEnd) {
        _cpLog('UI', 'CallScreen → delayed pop (2s) | endReason=${endReason?.name}');
        Future.delayed(const Duration(seconds: 2), () {
          if (mounted && !_hasPopped) {
            _cpLog('UI', 'CallScreen → pop (delayed) | endReason=${endReason?.name}');
            _hasPopped = true;
            Navigator.of(context).pop();
          }
        });
      } else {
        _cpLog('UI', 'CallScreen → pop immediately | status=${s.name} endReason=${endReason?.name}');
        _hasPopped = true;
        Navigator.of(context).pop();
      }
    }
  }

  @override
  void dispose() {
    _cpLog('UI', 'CallScreen dispose | callId=${_cs.state.value.callId}');
    _uiLog('CALL_SCREEN', 'CLOSE', 'callId=${_cs.state.value.callId} status=${_cs.state.value.status.name}');
    try {
      _proximitySubscription.cancel().catchError((e) {
        _cpLog('UI', 'CallScreen proximity cancel error | $e');
      });
    } catch (e) {
      _cpLog('UI', 'CallScreen proximity cancel sync error | $e');
    }
    _cs.state.removeListener(_onStateChange);
    _cs.state.removeListener(_onParticipantStateChange);
    _cs.isSpeaker.removeListener(_onAdapterStateChange);
    _cs.localVideoEnabled.removeListener(_onAdapterStateChange);
    _cs.remoteVideoEnabled.removeListener(_onAdapterStateChange);
    _toastTimer?.cancel();
    _autoHideTimer?.cancel();
    // isCallScreenVisible → Navigator.pop tetikler didPop → CallRouteObserver false set eder.
    super.dispose();
  }

  List<CallParticipant> _prevParticipants = [];

  void _onParticipantStateChange() {
    final cs = ref.read(callServiceProvider).state.value;
    final current = cs.participants;

    // Detect joined
    final loc = ref.read(localizationProvider);
    for (final p in current) {
      if (!_prevParticipants.any((pp) => pp.userId == p.userId)) {
        _showToast(loc.tOr('callParticipantJoined', '{username} aramaya katıldı').replaceAll('{username}', p.username));
      }
    }
    // Detect left/removed
    for (final p in _prevParticipants) {
      if (!current.any((pp) => pp.userId == p.userId)) {
        _showToast(loc.tOr('callParticipantLeft', '{username} aramadan ayrıldı').replaceAll('{username}', p.username));
      }
    }
    _prevParticipants = List.from(current);
  }

  void _showToast(String message) {
    _cpLog('UI', 'CallScreen toast | $message');
    _toastTimer?.cancel();
    if (mounted) {
      setState(() => _toastMessage = message);
      _toastTimer = Timer(const Duration(seconds: 3), () {
        if (mounted) setState(() => _toastMessage = null);
      });
    }
  }

  void _showInviteModal(BuildContext context, CallState cs) {
    if (cs.callId == null) return;
    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (_) => InviteToCallModal(callId: cs.callId!),
    );
  }

  void _showRemoveParticipantSheet(BuildContext context, CallParticipant p, CallState cs) {
    final loc = ref.read(localizationProvider);
    showModalBottomSheet(
      context: context,
      builder: (_) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text('@${p.username}', style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
              const SizedBox(height: 16),
              ListTile(
                leading: const Icon(Icons.person_remove, color: Colors.red),
                title: Text(loc.t('callRemoveParticipantTitle'), style: const TextStyle(color: Colors.red)),
                onTap: () {
                  Navigator.pop(context);
                  showDialog(
                    context: context,
                    builder: (_) => AlertDialog(
                      title: Text(loc.t('callRemoveParticipantTitle')),
                      content: Text(loc.tOr('callRemoveParticipantConfirm', '{username} kişisini aramadan çıkarmak istiyor musunuz?').replaceAll('{username}', p.username)),
                      actions: [
                        TextButton(onPressed: () => Navigator.pop(context), child: Text(loc.t('genericCancel'))),
                        TextButton(
                          onPressed: () {
                            Navigator.pop(context);
                            _cpLog('UI', 'Remove participant confirmed | userId=${p.userId}');
                            ref.read(callServiceProvider).removeParticipant(p.userId).catchError((e) {
                              _cpLog('UI', 'removeParticipant ERROR | $e');
                            });
                          },
                          child: Text(loc.t('callRemoveParticipantAction'), style: const TextStyle(color: Colors.red)),
                        ),
                      ],
                    ),
                  );
                },
              ),
            ],
          ),
        ),
      ),
    );
  }

  String _formatElapsed(Duration d) {
    final m = d.inMinutes.remainder(60).toString().padLeft(2, '0');
    final s = d.inSeconds.remainder(60).toString().padLeft(2, '0');
    return '$m:$s';
  }

  @override
  Widget build(BuildContext context) {
    _cpLog('UI', 'CallScreen build | status=${ref.read(callServiceProvider).state.value.status.name}');
    final loc = ref.watch(localizationProvider);
    return ValueListenableBuilder<CallState>(
      valueListenable: ref.read(callServiceProvider).state,
      builder: (context, cs, _) {
        final avatarUrl = (cs.otherAvatar ?? '').isNotEmpty
            ? ref.read(apiClientProvider).imgUrl(cs.otherAvatar)
            : null;
        final username = cs.otherUsername ?? '';
        // D-7: video/speaker state from adapter notifiers (not CallState)
        final isSpeaker = ref.read(callServiceProvider).isSpeaker.value;
        final localVideoEnabled = ref.read(callServiceProvider).localVideoEnabled.value;
        final remoteVideoEnabled = ref.read(callServiceProvider).remoteVideoEnabled.value;
        final isVideoMode = remoteVideoEnabled && cs.status == CallStatus.active;

        return Scaffold(
          backgroundColor: Colors.black,
          body: Stack(
            fit: StackFit.expand,
            children: [
              // Background
              if (avatarUrl != null)
                CachedNetworkImage(
                  imageUrl: avatarUrl,
                  cacheKey: TeqlifCacheManager.avatarCacheKey(username, avatarUrl),
                  cacheManager: TeqlifCacheManager(),
                  memCacheWidth: 400,
                  fit: BoxFit.cover,
                )
              else
                Container(color: AppColors.bg(context)),

              BackdropFilter(
                filter: ImageFilter.blur(sigmaX: 30, sigmaY: 30),
                child: Container(
                  color: AppColors.isDark(context)
                      ? Colors.black.withValues(alpha: 0.6)
                      : Colors.white.withValues(alpha: 0.6),
                ),
              ),

              // Remote video — BEFORE SafeArea so controls always render on top
              if (remoteVideoEnabled && cs.status == CallStatus.active) ...[
                Positioned.fill(
                  child: _RemoteVideoView(
                    room: ref.read(callServiceProvider).room,
                  ),
                ),
                Positioned.fill(
                  child: Container(color: Colors.black.withValues(alpha: 0.25)),
                ),
              ],

              // Tap anywhere on video to toggle controls (only in video mode)
              if (isVideoMode)
                Positioned.fill(
                  child: GestureDetector(
                    behavior: HitTestBehavior.translucent,
                    onTap: _toggleControls,
                  ),
                ),

              SafeArea(
                child: Stack(
                  children: [
                    // Minimize Button
                    Positioned(
                      top: 16,
                      left: 16,
                      child: IconButton(
                        icon: Icon(
                          Icons.keyboard_arrow_down,
                          color: AppColors.textPrimary(context),
                          size: 32,
                        ),
                        onPressed: () {
                          _cpLog('UI', 'CallScreen minimize tapped → pop');
                          _uiLog('CALL_SCREEN', 'MINIMIZE_TAP', 'callId=${ref.read(callServiceProvider).state.value.callId}');
                          _hasPopped = true;
                          // Prevent overlay from auto-pushing call screen back when
                          // isCallScreenVisible drops to false during the pop.
                          ref.read(callServiceProvider).preventCallScreenAutoOpen.value = true;
                          Navigator.of(context).pop();
                        },
                      ),
                    ),

                    // Poor connection banner — slides in/out at the top
                    Positioned(
                      top: 0,
                      left: 0,
                      right: 0,
                      child: AnimatedSlide(
                        duration: const Duration(milliseconds: 300),
                        curve: Curves.easeOut,
                        offset: cs.isPoorConnection && cs.status == CallStatus.active
                            ? Offset.zero
                            : const Offset(0, -1),
                        child: AnimatedOpacity(
                          duration: const Duration(milliseconds: 250),
                          opacity: cs.isPoorConnection && cs.status == CallStatus.active ? 1.0 : 0.0,
                          child: Container(
                            width: double.infinity,
                            padding: const EdgeInsets.symmetric(
                              horizontal: 16,
                              vertical: 8,
                            ),
                            color: Colors.orange.withValues(alpha: 0.92),
                            child: Row(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                const Icon(
                                  Icons.signal_wifi_bad,
                                  color: Colors.white,
                                  size: 16,
                                ),
                                const SizedBox(width: 6),
                                Text(
                                  loc.t('callAudioQualityPoor'),
                                  style: const TextStyle(
                                    color: Colors.white,
                                    fontSize: 13,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                    ),

                    Column(
                      children: [
                        // Hide avatar/name/status when remote video is fullscreen
                        if (!remoteVideoEnabled || cs.status != CallStatus.active) ...[
                          const SizedBox(height: 64),

                          // Avatar
                          Container(
                            width: 120,
                            height: 120,
                            decoration: BoxDecoration(
                              shape: BoxShape.circle,
                              boxShadow: [
                                BoxShadow(
                                  color: AppColors.isDark(context)
                                      ? Colors.white.withValues(alpha: 0.15)
                                      : Colors.black.withValues(alpha: 0.1),
                                  blurRadius: 32,
                                  spreadRadius: 8,
                                ),
                              ],
                            ),
                            child: ClipOval(
                              child: avatarUrl != null && avatarUrl.isNotEmpty
                                  ? CachedNetworkImage(
                                      imageUrl: avatarUrl,
                                      cacheKey: TeqlifCacheManager.avatarCacheKey(username, avatarUrl),
                                      cacheManager: TeqlifCacheManager(),
                                      memCacheWidth: 240,
                                      fit: BoxFit.cover,
                                      placeholder: (_, _) =>
                                          _Initials(username: username),
                                      errorWidget: (_, _, _) =>
                                          _Initials(username: username),
                                    )
                                  : _Initials(username: username),
                            ),
                          ),
                          const SizedBox(height: 24),

                          // Username
                          Text(
                            '@$username',
                            style: TextStyle(
                              color: AppColors.textPrimary(context),
                              fontSize: 26,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          const SizedBox(height: 10),

                          // Status / timer
                          ValueListenableBuilder<Duration>(
                            valueListenable: ref.read(callServiceProvider).elapsed,
                            builder: (context, elapsedDuration, _) {
                              return Text(
                                _statusText(cs.status, loc, elapsedDuration),
                                style: TextStyle(
                                  color: AppColors.textSecondary(context),
                                  fontSize: 16,
                                ),
                              );
                            },
                          ),
                        ] else ...[
                          // Video mode: show name + timer in a compact top bar
                          Padding(
                            padding: const EdgeInsetsDirectional.only(top: 16, start: 16, end: 16),
                            child: Row(
                              children: [
                                const SizedBox(width: 48), // space for minimize button
                                Expanded(
                                  child: Column(
                                    children: [
                                      Text(
                                        '@$username',
                                        style: const TextStyle(
                                          color: Colors.white,
                                          fontSize: 16,
                                          fontWeight: FontWeight.w600,
                                          shadows: [Shadow(blurRadius: 4, color: Colors.black54)],
                                        ),
                                      ),
                                      ValueListenableBuilder<Duration>(
                                        valueListenable: ref.read(callServiceProvider).elapsed,
                                        builder: (context, elapsed, _) => Text(
                                          _statusText(cs.status, loc, elapsed),
                                          style: const TextStyle(
                                            color: Colors.white70,
                                            fontSize: 13,
                                            shadows: [Shadow(blurRadius: 4, color: Colors.black54)],
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                                const SizedBox(width: 48), // symmetric
                              ],
                            ),
                          ),
                        ],

                        const Spacer(),

                        // Bottom Controls Panel
                        Container(
                          margin: const EdgeInsets.symmetric(
                            horizontal: 24,
                            vertical: 32,
                          ),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 24,
                            vertical: 24,
                          ),
                          decoration: BoxDecoration(
                            color: AppColors.surface(context).withValues(
                              alpha: AppColors.isDark(context) ? 0.25 : 0.8,
                            ),
                            borderRadius: BorderRadius.circular(32),
                            border: Border.all(
                              color: AppColors.border(
                                context,
                              ).withValues(alpha: 0.3),
                            ),
                          ),
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              // Chevron — video modunda her zaman görünür
                              if (isVideoMode)
                                GestureDetector(
                                  behavior: HitTestBehavior.opaque,
                                  onTap: _toggleControls,
                                  child: Padding(
                                    padding: const EdgeInsets.only(bottom: 10),
                                    child: AnimatedRotation(
                                      turns: _isControlsExpanded ? 0.0 : 0.5,
                                      duration: const Duration(milliseconds: 300),
                                      curve: Curves.easeInOut,
                                      child: Icon(
                                        Icons.keyboard_arrow_down,
                                        size: 22,
                                        color: AppColors.textSecondary(context),
                                      ),
                                    ),
                                  ),
                                ),

                              // Row 1 (mic · kamera · hoparlör) — video modunda collapse edilebilir
                              AnimatedSize(
                                duration: const Duration(milliseconds: 300),
                                curve: Curves.easeInOut,
                                clipBehavior: Clip.hardEdge,
                                child: (!isVideoMode || _isControlsExpanded) &&
                                        cs.status == CallStatus.active
                                    ? Column(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Row(
                                            mainAxisAlignment:
                                                MainAxisAlignment.spaceEvenly,
                                            children: [
                                              _ControlButton(
                                                icon: cs.isMuted
                                                    ? FontAwesomeIcons.microphoneSlash
                                                    : FontAwesomeIcons.microphone,
                                                label: cs.isMuted
                                                    ? loc.t('callUnmute')
                                                    : loc.t('callMute'),
                                                color: AppColors.isDark(context)
                                                    ? Colors.white.withValues(alpha: 0.2)
                                                    : Colors.black.withValues(alpha: 0.05),
                                                isLoading: _isTogglingMic,
                                                onTap: _handleMicToggle,
                                              ),
                                              _ControlButton(
                                                icon: localVideoEnabled
                                                    ? FontAwesomeIcons.videoSlash
                                                    : FontAwesomeIcons.video,
                                                label: localVideoEnabled
                                                    ? loc.t('callCameraOff')
                                                    : loc.t('callCameraOn'),
                                                color: localVideoEnabled
                                                    ? const Color(0xFF22C55E).withValues(alpha: 0.25)
                                                    : AppColors.isDark(context)
                                                    ? Colors.white.withValues(alpha: 0.2)
                                                    : Colors.black.withValues(alpha: 0.05),
                                                isLoading: _isTogglingCamera,
                                                onTap: _handleCameraToggle,
                                              ),
                                              _ControlButton(
                                                icon: FontAwesomeIcons.volumeHigh,
                                                label: loc.t('callSpeaker'),
                                                color: isSpeaker
                                                    ? const Color(0xFF22C55E).withValues(alpha: 0.25)
                                                    : AppColors.isDark(context)
                                                    ? Colors.white.withValues(alpha: 0.2)
                                                    : Colors.black.withValues(alpha: 0.05),
                                                onTap: () => ref.read(callServiceProvider)
                                                    .setSpeaker(!isSpeaker),
                                              ),
                                            ],
                                          ),
                                          const SizedBox(height: 24),
                                        ],
                                      )
                                    : const SizedBox(width: double.infinity),
                              ),

                              // End call button row
                              Row(
                                mainAxisAlignment:
                                    MainAxisAlignment.spaceEvenly,
                                children: [
                                  if (cs.status == CallStatus.active)
                                    _ControlButton(
                                      icon: FontAwesomeIcons.message,
                                      label: loc.t('callChat'),
                                      color: AppColors.isDark(context)
                                          ? Colors.white.withValues(alpha: 0.2)
                                          : Colors.black.withValues(
                                              alpha: 0.05,
                                            ),
                                      onTap: () {
                                        final id = cs.otherUserId;
                                        final username = cs.otherUsername ?? '';
                                        if (id != null) {
                                          // Prevent overlay from re-pushing call screen when
                                          // pushReplacement drops isCallScreenVisible to false.
                                          ref.read(callServiceProvider).preventCallScreenAutoOpen.value = true;
                                          Navigator.pushReplacement(
                                            context,
                                            MaterialPageRoute(
                                              builder: (_) => DirectChatScreen(
                                                otherUserId: id,
                                                displayName: '@$username',
                                                otherHandle: username,
                                              ),
                                            ),
                                          );
                                        } else {
                                          Navigator.pop(context);
                                        }
                                      },
                                    )
                                  else
                                    const SizedBox(
                                      width: 60,
                                    ), // Placeholder to keep center alignment
                                  // End call button
                                  if (cs.status == CallStatus.dialing ||
                                      cs.status == CallStatus.waiting ||
                                      cs.status == CallStatus.connecting ||
                                      cs.status == CallStatus.active ||
                                      cs.status == CallStatus.reconnecting)
                                    GestureDetector(
                                      onTap: () {
                                        final svc = ref.read(callServiceProvider);
                                        _cpLog('END', 'CallScreen END/LEAVE tapped | callId=${svc.state.value.callId} isGroupGuest=${svc.state.value.isGroupGuest}');
                                        _uiLog('CALL_SCREEN', 'END_TAP', 'callId=${svc.state.value.callId} isGroupGuest=${svc.state.value.isGroupGuest}');
                                        if (svc.state.value.isGroupGuest) {
                                          svc.leaveGroupCall();
                                        } else {
                                          svc.endCall();
                                        }
                                      },
                                      child: Container(
                                        width: 72,
                                        height: 72,
                                        decoration: BoxDecoration(
                                          color: const Color(0xFFEF4444),
                                          shape: BoxShape.circle,
                                          boxShadow: [
                                            BoxShadow(
                                              color: const Color(
                                                0xFFEF4444,
                                              ).withValues(alpha: 0.45),
                                              blurRadius: 16,
                                            ),
                                          ],
                                        ),
                                        child: Center(
                                          child: Icon(
                                            Icons.call_end,
                                            color: Colors.white,
                                            size: 32,
                                          ),
                                        ),
                                      ),
                                    ),

                                  if (cs.status == CallStatus.active)
                                    _ControlButton(
                                      icon: FontAwesomeIcons.userPlus,
                                      label: loc.t('callAddPerson'),
                                      color: AppColors.isDark(context)
                                          ? Colors.white.withValues(alpha: 0.2)
                                          : Colors.black.withValues(alpha: 0.05),
                                      onTap: () {
                                        _cpLog('UI', 'Invite person tap | callId=${cs.callId}');
                                        _showInviteModal(context, cs);
                                      },
                                    )
                                  else
                                    const SizedBox(width: 60), // Placeholder
                                ],
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ],
                ),
              ),

              // Local video PiP — freely draggable anywhere on screen
              if (localVideoEnabled && cs.status == CallStatus.active)
                Builder(builder: (context) {
                  const double pipW = 100, pipH = 140, pad = 8;
                  final size = MediaQuery.of(context).size;
                  _pipPos ??= Offset(
                    size.width - pipW - 16,
                    size.height - pipH - 200,
                  );
                  return Positioned(
                    left: _pipPos!.dx,
                    top: _pipPos!.dy,
                    child: GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onPanUpdate: (d) {
                        setState(() {
                          _pipPos = Offset(
                            (_pipPos!.dx + d.delta.dx).clamp(pad, size.width - pipW - pad),
                            (_pipPos!.dy + d.delta.dy).clamp(pad, size.height - pipH - pad),
                          );
                        });
                      },
                      child: ClipRRect(
                        borderRadius: BorderRadius.circular(12),
                        child: SizedBox(
                          width: pipW,
                          height: pipH,
                          child: IgnorePointer(
                            child: _LocalVideoView(
                              room: ref.read(callServiceProvider).room,
                            ),
                          ),
                        ),
                      ),
                    ),
                  );
                }),

              // Camera switch button — top-right when local video active
              if (localVideoEnabled && cs.status == CallStatus.active)
                Positioned(
                  top: 16,
                  right: 16,
                  child: SafeArea(
                    child: GestureDetector(
                      onTap: () {
                        _cpLog('UI', 'Camera switch tap');
                        ref.read(callServiceProvider).switchCamera();
                      },
                      child: Container(
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: Colors.black.withValues(alpha: 0.5),
                          shape: BoxShape.circle,
                        ),
                        child: const Icon(
                          Icons.flip_camera_ios,
                          color: Colors.white,
                          size: 22,
                        ),
                      ),
                    ),
                  ),
                ),

              // Participant avatar strip — top center when group call active
              if (cs.status == CallStatus.active && cs.participants.isNotEmpty)
                Positioned(
                  top: 60,
                  left: 0,
                  right: 0,
                  child: _ParticipantStrip(
                    participants: cs.participants,
                    onLongPress: (p) => _showRemoveParticipantSheet(context, p, cs),
                  ),
                ),

              // Toast — bottom center, 3s auto-dismiss
              if (_toastMessage != null)
                Positioned(
                  bottom: 160,
                  left: 32,
                  right: 32,
                  child: Center(
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                      decoration: BoxDecoration(
                        color: Colors.black.withValues(alpha: 0.75),
                        borderRadius: BorderRadius.circular(24),
                      ),
                      child: Text(
                        _toastMessage!,
                        style: const TextStyle(color: Colors.white, fontSize: 13),
                        textAlign: TextAlign.center,
                      ),
                    ),
                  ),
                ),

              // Proximity black overlay
              if (_isNear)
                Positioned.fill(child: Container(color: Colors.black)),
            ],
          ),
        );
      },
    );
  }

  String _statusText(CallStatus s, TranslationPack loc, Duration elapsed) {
    if (s == CallStatus.active) {
      final formatted = _formatElapsed(elapsed);
      if (elapsed.inSeconds <= 5) {
        _cpLog('TIMER', 'CallScreen UI RENDER | elapsed=${elapsed.inMilliseconds}ms ($formatted) acceptedAt=${ref.read(callServiceProvider).state.value.acceptedAt?.toIso8601String() ?? "NULL"}');
      }
      return formatted;
    }
    if (s == CallStatus.ended) {
      final endReason = ref.read(callServiceProvider).state.value.endReason;
      return switch (endReason) {
        EndReason.rejected => loc.t('callRejected'),
        EndReason.missed => loc.t('callMissed'),
        EndReason.noAnswer => loc.t('callNoAnswer'),
        EndReason.busy => loc.t('callBusy'),
        EndReason.unreachable => loc.t('callUnreachable'),
        EndReason.permissionDenied => loc.t('callEnded'),
        _ => loc.t('callEnded'),
      };
    }
    return switch (s) {
      CallStatus.dialing || CallStatus.waiting => loc.t('callCalling'),
      CallStatus.connecting => loc.t('callConnecting'),
      CallStatus.reconnecting => loc.t('callReconnecting'),
      _ => loc.t('callConnecting'),
    };
  }
}

class _ControlButton extends ConsumerWidget {
  final FaIconData icon;
  final String label;
  final Color color;
  final VoidCallback onTap;
  final bool isLoading;

  const _ControlButton({
    required this.icon,
    required this.label,
    required this.color,
    required this.onTap,
    this.isLoading = false,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return GestureDetector(
      onTap: isLoading ? null : onTap,
      child: Opacity(
        opacity: isLoading ? 0.5 : 1.0,
        child: Column(
          children: [
            Container(
              width: 60,
              height: 60,
              decoration: BoxDecoration(color: color, shape: BoxShape.circle),
              child: Center(
                child: isLoading
                    ? SizedBox(
                        width: 24,
                        height: 24,
                        child: CircularProgressIndicator(
                          strokeWidth: 2.5,
                          color: AppColors.textPrimary(context),
                        ),
                      )
                    : FaIcon(
                        icon,
                        color: AppColors.textPrimary(context),
                        size: 22,
                      ),
              ),
            ),
            const SizedBox(height: 10),
            Text(
              label,
              style: TextStyle(
                color: AppColors.textPrimary(context),
                fontSize: 13,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _Initials extends ConsumerWidget {
  final String username;
  const _Initials({required this.username});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Container(
      color: AppColors.surfaceVariant(context),
      alignment: Alignment.center,
      child: Text(
        username.isNotEmpty ? username[0].toUpperCase() : '?',
        style: TextStyle(
          color: AppColors.textPrimary(context),
          fontSize: 48,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}

// ── Remote video fullscreen view ─────────────────────────────────────────────

class _RemoteVideoView extends ConsumerWidget {
  final Room? room;
  const _RemoteVideoView({this.room});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final room = this.room;
    if (room == null) return const SizedBox.shrink();
    final remote = room.remoteParticipants.values.firstOrNull;
    if (remote == null) return const SizedBox.shrink();
    final pub = remote.videoTrackPublications
        .where((p) => p.subscribed && p.track != null)
        .firstOrNull;
    if (pub?.track == null) return const SizedBox.shrink();
    return VideoTrackRenderer(pub!.track as VideoTrack);
  }
}

// ── Local video PiP view ──────────────────────────────────────────────────────

class _LocalVideoView extends ConsumerWidget {
  final Room? room;
  const _LocalVideoView({this.room});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final room = this.room;
    if (room == null) return const SizedBox.shrink();
    final pub = room.localParticipant?.videoTrackPublications
        .where((p) => p.track != null)
        .firstOrNull;
    if (pub?.track == null) return const SizedBox.shrink();
    return VideoTrackRenderer(pub!.track as VideoTrack, mirrorMode: VideoViewMirrorMode.mirror);
  }
}

// ── Participant avatar strip ──────────────────────────────────────────────────

class _ParticipantStrip extends ConsumerWidget {
  final List<CallParticipant> participants;
  final void Function(CallParticipant) onLongPress;

  const _ParticipantStrip({
    required this.participants,
    required this.onLongPress,
  });

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final shown = participants.take(3).toList();
    final extra = participants.length - 3;
    return Center(
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          for (final p in shown)
            GestureDetector(
              onLongPress: () => onLongPress(p),
              child: Tooltip(
                message: '@${p.username}',
                child: Container(
                  margin: const EdgeInsets.symmetric(horizontal: 4),
                  width: 40,
                  height: 40,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    border: Border.all(color: Colors.white, width: 2),
                  ),
                  child: ClipOval(
                    child: p.avatar != null && p.avatar!.isNotEmpty
                        ? CachedNetworkImage(
                            imageUrl: ref.read(apiClientProvider).imgUrl(p.avatar!),
                            cacheKey: TeqlifCacheManager.avatarCacheKey(p.userId, ref.read(apiClientProvider).imgUrl(p.avatar!)),
                            cacheManager: TeqlifCacheManager(),
                            memCacheWidth: 80,
                            fit: BoxFit.cover,
                          )
                        : Container(
                            color: Colors.grey.shade700,
                            alignment: Alignment.center,
                            child: Text(
                              p.username.isNotEmpty ? p.username[0].toUpperCase() : '?',
                              style: const TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.bold),
                            ),
                          ),
                  ),
                ),
              ),
            ),
          if (extra > 0)
            Container(
              margin: const EdgeInsetsDirectional.only(start: 4),
              width: 40,
              height: 40,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: Colors.black.withValues(alpha: 0.5),
                border: Border.all(color: Colors.white, width: 2),
              ),
              alignment: Alignment.center,
              child: Text('+$extra', style: const TextStyle(color: Colors.white, fontSize: 12, fontWeight: FontWeight.bold)),
            ),
        ],
      ),
    );
  }
}

// ── InviteToCallModal ─────────────────────────────────────────────────────────

class InviteToCallModal extends ConsumerStatefulWidget {
  final int callId;
  const InviteToCallModal({super.key, required this.callId});

  @override
  ConsumerState<InviteToCallModal> createState() => _InviteToCallModalState();
}

class _InviteToCallModalState extends ConsumerState<InviteToCallModal> {
  final TextEditingController _search = TextEditingController();
  String _searchQuery = '';

  @override
  void initState() {
    super.initState();
    _search.addListener(_onSearch);
  }

  @override
  void dispose() {
    _search.removeListener(_onSearch);
    _search.dispose();
    super.dispose();
  }

  void _onSearch() {
    setState(() {
      _searchQuery = _search.text.toLowerCase();
    });
  }

  @override
  Widget build(BuildContext context) {
    final stateAsync = ref.watch(inviteToCallProvider);
    final loc = ref.watch(localizationProvider);

    return Container(
      decoration: BoxDecoration(
        color: AppColors.surface(context),
        borderRadius: const BorderRadius.vertical(top: Radius.circular(24)),
      ),
      padding: EdgeInsets.only(
        bottom: MediaQuery.of(context).viewInsets.bottom + 16,
        left: 24,
        right: 24,
        top: 16,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Center(
            child: Container(
              width: 40,
              height: 4,
              decoration: BoxDecoration(
                color: AppColors.border(context),
                borderRadius: BorderRadius.circular(2),
              ),
            ),
          ),
          const SizedBox(height: 16),
          Text(
            'Aramaya Davet Et',
            style: TextStyle(
              fontSize: 18,
              fontWeight: FontWeight.bold,
              color: AppColors.textPrimary(context),
            ),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _search,
            decoration: InputDecoration(
              hintText: 'Takip ettiklerini ara...',
              prefixIcon: const Icon(Icons.search),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
              isDense: true,
            ),
          ),
          const SizedBox(height: 12),
          stateAsync.when(
            data: (state) {
              if (state.loading) {
                return const Center(child: CircularProgressIndicator());
              }
              
              final filtered = _searchQuery.isEmpty
                  ? state.following
                  : state.following.where((u) {
                      final name = (u['username'] as String? ?? '').toLowerCase();
                      return name.contains(_searchQuery);
                    }).toList();
                    
              if (filtered.isEmpty) {
                return Center(
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 24),
                    child: Text(loc.t('callNoParticipantsFound'), style: TextStyle(color: AppColors.textSecondary(context))),
                  ),
                );
              }
              
              return ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 320),
                child: ListView.builder(
                  shrinkWrap: true,
                  itemCount: filtered.length,
                  itemBuilder: (_, i) {
                    final u = filtered[i];
                    final uid = u['id'] as int;
                    final username = u['username'] as String? ?? '';
                    final avatar = u['avatar'] as String?;
                    final inviteStatus = state.inviteState[uid];
                    final isInThisCall = u['in_this_call'] == true;
                    final isInOtherCall = u['in_other_call'] == true;

                    return ListTile(
                      leading: CircleAvatar(
                        backgroundImage: (avatar != null && avatar.isNotEmpty)
                            ? CachedNetworkImageProvider(ref.read(apiClientProvider).imgUrl(avatar), cacheKey: TeqlifCacheManager.avatarCacheKey(uid, ref.read(apiClientProvider).imgUrl(avatar)), cacheManager: TeqlifCacheManager())
                            : null,
                        child: (avatar == null || avatar.isEmpty)
                            ? Text(username.isNotEmpty ? username[0].toUpperCase() : '?')
                            : null,
                      ),
                      title: Text('@$username'),
                      trailing: isInThisCall
                          ? Text(loc.t('callStatusInCall'), style: const TextStyle(color: Colors.grey, fontSize: 12))
                          : isInOtherCall
                          ? Text(loc.t('callStatusBusy'), style: const TextStyle(color: Colors.red, fontSize: 12))
                          : inviteStatus == 'pending'
                          ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                          : inviteStatus == 'sent'
                          ? const Icon(Icons.check_circle, color: Colors.green)
                          : TextButton(
                              onPressed: () {
                                ref.read(inviteToCallProvider.notifier).sendInvite(widget.callId, uid);
                              },
                              child: Text(loc.t('callInviteBtn')),
                            ),
                    );
                  },
                ),
              );
            },
            loading: () => const Center(child: CircularProgressIndicator()),
            error: (_, _) => Center(child: Text(loc.t('genericError'))),
          ),
        ],
      ),
    );
  }
}
