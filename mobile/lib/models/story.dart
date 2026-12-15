// Backend `UserStoryGroupResponse` hybrid şemasının Flutter karşılığı.
// story_type değerleri:
//   'video'         → normal video hikayesi; videoUrl dolu.
//   'live_redirect' → kullanıcı şu an canlı yayında; streamId dolu, video alanları null.

class StoryAuthor {
  final int id;
  final String username;
  final String fullName;
  final String? profileImageUrl;
  final String? profileImageThumbUrl;
  final String userType;
  final bool hasStory;
  final bool isLive;
  final int? activeStreamId;

  StoryAuthor({
    required this.id,
    required this.username,
    required this.fullName,
    this.profileImageUrl,
    this.profileImageThumbUrl,
    this.userType = 'standard',
    this.hasStory = false,
    this.isLive = false,
    this.activeStreamId,
  });

  factory StoryAuthor.fromJson(Map<String, dynamic> json) => StoryAuthor(
        id: json['id'] as int,
        username: json['username'] as String,
        fullName: json['full_name'] as String,
        profileImageUrl: json['profile_image_url'] as String?,
        profileImageThumbUrl: json['profile_image_thumb_url'] as String?,
        userType: json['user_type'] as String? ?? 'standard',
        hasStory: json['has_story'] as bool? ?? false,
        isLive: json['is_live'] as bool? ?? false,
        activeStreamId: json['active_stream_id'] as int?,
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        'username': username,
        'full_name': fullName,
        'profile_image_url': profileImageUrl,
        'profile_image_thumb_url': profileImageThumbUrl,
        'user_type': userType,
        'has_story': hasStory,
        'is_live': isLive,
        'active_stream_id': activeStreamId,
      };
}

class StoryItem {
  final int id;

  /// 'video' veya 'live_redirect'
  final String storyType;

  // ── Video alanları (storyType == 'video' olduğunda dolu) ──────────────────
  final String? videoUrl;
  final String? thumbnailUrl;
  final DateTime? expiresAt;
  final DateTime? createdAt;

  // ── Canlı yayın alanı (storyType == 'live_redirect' olduğunda dolu) ───────
  final int? streamId;

  // ── Beğeni alanları ───────────────────────────────────────────────────────
  final int likesCount;
  final bool isLiked;

  // ── Görüntülenme (yalnızca kendi hikayelerinde dolu) ──────────────────────
  final int viewsCount;

  bool get isVideo => storyType == 'video';
  bool get isImage => storyType == 'image';
  bool get isLiveRedirect => storyType == 'live_redirect';

  StoryItem({
    required this.id,
    required this.storyType,
    this.videoUrl,
    this.thumbnailUrl,
    this.expiresAt,
    this.createdAt,
    this.streamId,
    this.likesCount = 0,
    this.isLiked = false,
    this.viewsCount = 0,
  });

  factory StoryItem.fromJson(Map<String, dynamic> json) => StoryItem(
        id: json['id'] as int,
        storyType: json['story_type'] as String,
        videoUrl: json['video_url'] as String?,
        thumbnailUrl: json['thumbnail_url'] as String?,
        expiresAt: json['expires_at'] != null
            ? DateTime.parse(json['expires_at'] as String)
            : null,
        createdAt: json['created_at'] != null
            ? DateTime.parse(json['created_at'] as String)
            : null,
        streamId: json['stream_id'] as int?,
        likesCount: json['likes_count'] as int? ?? 0,
        isLiked: json['is_liked'] as bool? ?? false,
        viewsCount: json['views_count'] as int? ?? 0,
      );

  StoryItem copyWith({bool? isLiked, int? likesCount}) => StoryItem(
        id: id,
        storyType: storyType,
        videoUrl: videoUrl,
        thumbnailUrl: thumbnailUrl,
        expiresAt: expiresAt,
        createdAt: createdAt,
        streamId: streamId,
        likesCount: likesCount ?? this.likesCount,
        isLiked: isLiked ?? this.isLiked,
        viewsCount: viewsCount,
      );

  Map<String, dynamic> toJson() => {
        'id': id,
        'story_type': storyType,
        'video_url': videoUrl,
        'thumbnail_url': thumbnailUrl,
        'expires_at': expiresAt?.toIso8601String(),
        'created_at': createdAt?.toIso8601String(),
        'stream_id': streamId,
        'likes_count': likesCount,
        'is_liked': isLiked,
        'views_count': viewsCount,
      };
}

class StoryViewer {
  final int userId;
  final String username;
  final String fullName;
  final String? profileImageThumbUrl;
  final DateTime viewedAt;

  StoryViewer({
    required this.userId,
    required this.username,
    required this.fullName,
    this.profileImageThumbUrl,
    required this.viewedAt,
  });

  factory StoryViewer.fromJson(Map<String, dynamic> json) => StoryViewer(
        userId: json['user_id'] as int,
        username: json['username'] as String,
        fullName: json['full_name'] as String,
        profileImageThumbUrl: json['profile_image_thumb_url'] as String?,
        viewedAt: DateTime.parse(json['viewed_at'] as String),
      );
}

class StoryLiker {
  final int userId;
  final String username;
  final String fullName;
  final String? profileImageThumbUrl;
  final DateTime likedAt;

  StoryLiker({
    required this.userId,
    required this.username,
    required this.fullName,
    this.profileImageThumbUrl,
    required this.likedAt,
  });

  factory StoryLiker.fromJson(Map<String, dynamic> json) => StoryLiker(
        userId: json['user_id'] as int,
        username: json['username'] as String,
        fullName: json['full_name'] as String,
        profileImageThumbUrl: json['profile_image_thumb_url'] as String?,
        likedAt: DateTime.parse(json['liked_at'] as String),
      );
}

class UserStoryGroup {
  final StoryAuthor user;

  /// Hybrid öğe listesi: önce videolar (created_at ASC), sonunda live_redirect (varsa).
  final List<StoryItem> items;
  final DateTime latestActivityAt;

  UserStoryGroup({
    required this.user,
    required this.items,
    required this.latestActivityAt,
  });

  factory UserStoryGroup.fromJson(Map<String, dynamic> json) => UserStoryGroup(
        user: StoryAuthor.fromJson(json['user'] as Map<String, dynamic>),
        items: (json['items'] as List)
            .map((s) => StoryItem.fromJson(s as Map<String, dynamic>))
            .toList(),
        latestActivityAt:
            DateTime.parse(json['latest_activity_at'] as String),
      );

  UserStoryGroup copyWith({List<StoryItem>? items}) => UserStoryGroup(
        user: user,
        items: items ?? this.items,
        latestActivityAt: latestActivityAt,
      );

  Map<String, dynamic> toJson() => {
        'user': user.toJson(),
        'items': items.map((e) => e.toJson()).toList(),
        'latest_activity_at': latestActivityAt.toIso8601String(),
      };
}
