import 'dart:async';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/app_event_bus.dart';
import '../../../services/storage_service.dart';
import '../../../services/story_service.dart';
import '../../../services/stream_service.dart';
import '../../../models/stream.dart';
import '../../../models/story.dart';

class StoryViewerState {
  final int? currentUserId;

  const StoryViewerState({
    this.currentUserId,
  });

  StoryViewerState copyWith({
    int? currentUserId,
  }) {
    return StoryViewerState(
      currentUserId: currentUserId ?? this.currentUserId,
    );
  }
}

class StoryViewerViewModel extends AsyncNotifier<StoryViewerState> {
  @override
  FutureOr<StoryViewerState> build() async {
    final info = await StorageService.getUserInfo();
    return StoryViewerState(
      currentUserId: info?['id'] as int?,
    );
  }

  Future<Map<String, dynamic>> toggleLike(int storyId) async {
    final result = await ref.read(storyServiceProvider).toggleLike(storyId);
    ref.read(appEventBusProvider).fire(StoryLikeUpdatedEvent(
      storyId: storyId,
      isLiked: result['is_liked'] as bool,
      likesCount: result['likes_count'] as int,
    ));
    return result;
  }

  Future<bool> deleteStory(int storyId) async {
    try {
      await ref.read(storyServiceProvider).deleteStory(storyId);
      return true;
    } catch (e) {
      return false;
    }
  }

  void recordView(int storyId) {
    ref.read(storyServiceProvider).recordStoryView(storyId).catchError((_) {});
  }

  Future<StreamOut?> getActiveStreamForUser(int userId) async {
    try {
      final streams = await ref.read(streamServiceProvider).getActiveStreams();
      final idx = streams.indexWhere((s) => s.host.id == userId);
      if (idx != -1) return streams[idx];
    } catch (e) {
      // Ignore
    }
    return null;
  }
}

final storyViewerViewModelProvider = AsyncNotifierProvider<StoryViewerViewModel, StoryViewerState>(() {
  return StoryViewerViewModel();
});

// ── Viewers Sheet ViewModel ───────────────────────────────────────────────────

class StoryViewersViewModel extends AutoDisposeFamilyAsyncNotifier<List<StoryViewer>, int> {
  @override
  FutureOr<List<StoryViewer>> build(int arg) async {
    return ref.read(storyServiceProvider).getStoryViewers(arg);
  }
}

final storyViewersViewModelProvider = AutoDisposeAsyncNotifierProviderFamily<StoryViewersViewModel, List<StoryViewer>, int>(() {
  return StoryViewersViewModel();
});

// ── Likers Sheet ViewModel ────────────────────────────────────────────────────

class StoryLikersViewModel extends AutoDisposeFamilyAsyncNotifier<List<StoryLiker>, int> {
  @override
  FutureOr<List<StoryLiker>> build(int arg) async {
    return ref.read(storyServiceProvider).getStoryLikers(arg);
  }
}

final storyLikersViewModelProvider = AutoDisposeAsyncNotifierProviderFamily<StoryLikersViewModel, List<StoryLiker>, int>(() {
  return StoryLikersViewModel();
});
