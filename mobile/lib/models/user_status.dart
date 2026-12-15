class UserStatus {
  final int userId;
  final bool isLive;
  final bool hasStory;
  final int? activeStreamId;
  final DateTime? storyExpiresAt;

  const UserStatus({
    required this.userId,
    this.isLive = false,
    this.hasStory = false,
    this.activeStreamId,
    this.storyExpiresAt,
  });

  UserStatus copyWith({
    bool? isLive,
    bool? hasStory,
    int? activeStreamId,
    DateTime? storyExpiresAt,
    bool clearStreamId = false,
    bool clearStoryExpiry = false,
  }) {
    return UserStatus(
      userId: userId,
      isLive: isLive ?? this.isLive,
      hasStory: hasStory ?? this.hasStory,
      activeStreamId: clearStreamId ? null : (activeStreamId ?? this.activeStreamId),
      storyExpiresAt: clearStoryExpiry ? null : (storyExpiresAt ?? this.storyExpiresAt),
    );
  }

  factory UserStatus.fromWs(Map<String, dynamic> data) {
    DateTime? expiresAt;
    final raw = data['story_expires_at'];
    if (raw is String) {
      expiresAt = DateTime.tryParse(raw)?.toLocal();
    }
    return UserStatus(
      userId: (data['user_id'] as num).toInt(),
      isLive: data['is_live'] as bool? ?? false,
      hasStory: data['has_story'] as bool? ?? false,
      activeStreamId: (data['active_stream_id'] as num?)?.toInt(),
      storyExpiresAt: expiresAt,
    );
  }

  factory UserStatus.fromEndpoint({
    required int userId,
    required bool isLive,
    required bool hasStory,
    int? activeStreamId,
  }) {
    return UserStatus(
      userId: userId,
      isLive: isLive,
      hasStory: hasStory,
      activeStreamId: activeStreamId,
    );
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is UserStatus &&
          other.userId == userId &&
          other.isLive == isLive &&
          other.hasStory == hasStory &&
          other.activeStreamId == activeStreamId;

  @override
  int get hashCode => Object.hash(userId, isLive, hasStory, activeStreamId);
}
