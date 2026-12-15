import 'package:flutter/material.dart';
import 'package:teqlif/core/network/api_client.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../core/user_tier.dart';
import '../ui_library/components/avatars/teq_avatar.dart';

class SellerAvatarCard extends ConsumerWidget {
  final Map<String, dynamic> seller;
  final VoidCallback onTap;

  const SellerAvatarCard({super.key, required this.seller, required this.onTap});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final rawAvatar = seller['profile_image_url'] as String?;
    final avatarUrl = rawAvatar != null ? ref.read(apiClientProvider).imgUrl(rawAvatar) : null;
    final username = seller['username'] as String? ?? '';
    final isVerified = seller['is_verified'] == true;
    final sellerUserType = seller['user_type'] as String? ?? UserTier.standard;

    return GestureDetector(
      onTap: onTap,
      child: Container(
        width: 72,
        margin: const EdgeInsetsDirectional.only(end: 12),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            TeqAvatar(
              size: 62,
              imageUrl: avatarUrl,
              username: username,
              userType: sellerUserType,
              isLive: seller['is_live'] as bool? ?? false,
              hasStory: seller['has_story'] as bool? ?? false,
              activeStreamId: seller['active_stream_id'] as int?,
              userId: seller['id'] as int?,
            ),
            const SizedBox(height: 6),
            Row(
              mainAxisSize: MainAxisSize.min,
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Flexible(
                  child: Text(
                    '@$username',
                    style: const TextStyle(fontSize: 10, fontWeight: FontWeight.w600),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    textAlign: TextAlign.center,
                  ),
                ),
                if (isVerified)
                  const Padding(
                    padding: EdgeInsetsDirectional.only(start: 3),
                    child: Icon(Icons.verified, size: 12, color: Color(0xFF2563EB)),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

}
