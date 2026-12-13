import 'package:hive_flutter/hive_flutter.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Kullanıcının son aramalarını Hive'a şifreli olmayan küçük bir box'ta saklar.
/// Lazy open pattern: Box ilk erişimde açılır, sonraki çağrılarda cached kullanılır.
/// Max 10 giriş; dedup + LRU (en yeni başa).
class SearchHistoryService {
  static const _kBoxName = 'search_history';
  static const _kKey = 'entries';
  static const _kMax = 10;

  static Future<Box<dynamic>> _box() async {
    if (Hive.isBoxOpen(_kBoxName)) return Hive.box(_kBoxName);
    return Hive.openBox(_kBoxName);
  }

  static Future<List<String>> getHistory() async {
    final box = await _box();
    final raw = box.get(_kKey);
    if (raw == null) return const [];
    return List<String>.from(raw as List);
  }

  static Future<void> addEntry(String query) async {
    final q = query.trim();
    if (q.isEmpty) return;
    final box = await _box();
    final current = List<String>.from(box.get(_kKey) as List? ?? []);
    current.remove(q);
    current.insert(0, q);
    if (current.length > _kMax) current.removeRange(_kMax, current.length);
    await box.put(_kKey, current);
  }

  static Future<void> removeEntry(String query) async {
    final box = await _box();
    final current = List<String>.from(box.get(_kKey) as List? ?? []);
    if (!current.remove(query)) return;
    await box.put(_kKey, current);
  }

  static Future<void> clearAll() async {
    final box = await _box();
    await box.put(_kKey, <String>[]);
  }
}

final searchHistoryServiceProvider = Provider<SearchHistoryService>(
  (_) => SearchHistoryService(),
);
