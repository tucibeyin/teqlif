import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:teqlif/core/network/api_client.dart';

import '../core/user_tier.dart';
import '../ui_library/components/avatars/teq_avatar.dart';
import '../config/app_colors.dart';

class StreamerAvatarCard extends ConsumerWidget {
  final Map<String, dynamic> streamer;
  final VoidCallback? onTap;

  const StreamerAvatarCard({super.key, required this.streamer, this.onTap});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final rawUrl = (streamer['profile_image_url'] as String?) ?? '';
    final imageUrl =
        rawUrl.isNotEmpty ? ref.read(apiClientProvider).imgUrl(rawUrl) : null;
    final isVerified = streamer['is_verified'] == true;
    final username = streamer['username'] as String? ?? '';

    return GestureDetector(
      onTap: onTap,
      child: SizedBox(
        width: 72,
        child: Padding(
          padding: const EdgeInsetsDirectional.only(end: 12),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TeqAvatar(
                size: 62,
                imageUrl: imageUrl,
                username: username,
                userType: streamer['user_type'] as String? ?? UserTier.standard,
                isLive: streamer['is_live'] as bool? ?? false,
                hasStory: streamer['has_story'] as bool? ?? false,
                activeStreamId: streamer['active_stream_id'] as int?,
                userId: streamer['id'] as int?,
              ),
              const SizedBox(height: 5),
              Row(
                mainAxisSize: MainAxisSize.min,
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Flexible(
                    child: Text(
                      '@$username',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.w500,
                        color: AppColors.textPrimary(context),
                      ),
                    ),
                  ),
                  if (isVerified)
                    const Padding(
                      padding: EdgeInsetsDirectional.only(start: 3),
                      child: Icon(
                        Icons.verified,
                        size: 12,
                        color: Color(0xFF2563EB),
                      ),
                    ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}
