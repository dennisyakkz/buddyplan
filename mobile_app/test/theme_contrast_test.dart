// VER-MOB-070 (REQ-MOB-070, REQ-DSH-044, REQ-DSH-045): the mobile app's colours are the shared palette,
// and every pair it draws is readable in light and dark mode.
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:buddyplan_mobile/ui/buddyplan_colors.dart';

double _channel(double v) =>
    v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4).toDouble();

double _luminance(Color c) =>
    0.2126 * _channel(c.r) +
    0.7152 * _channel(c.g) +
    0.0722 * _channel(c.b);

double contrast(Color a, Color b) {
  final x = _luminance(a), y = _luminance(b);
  return (max(x, y) + 0.05) / (min(x, y) + 0.05);
}

void expectAtLeast(double minimum, Map<String, (Color, Color)> pairs) {
  pairs.forEach((what, p) {
    final r = contrast(p.$1, p.$2);
    expect(r, greaterThanOrEqualTo(minimum),
        reason: '$what is ${r.toStringAsFixed(2)}:1');
  });
}

void main() {
  test('palette values', () {
    expect(BuddyplanColors.mutedSlate, const Color(0xFF5A6A7E));
    expect(BuddyplanColors.controlBorder, const Color(0xFF7B8BA0));
    expect(BuddyplanColors.error, const Color(0xFFC53030));
    expect(BuddyplanColors.success, const Color(0xFF276749));
    expect(BuddyplanColors.coralText, const Color(0xFFB5533F));
    expect(BuddyplanColors.lightTeal, const Color(0xFF4FB3B3));
    expect(BuddyplanColors.controlBorderDark, const Color(0xFF8090A6));
    expect(BuddyplanColors.coralTextDark, const Color(0xFFE8957F));
  });

  test('text is readable (4.5:1)', () {
    for (final bg in [BuddyplanColors.background, BuddyplanColors.card]) {
      expectAtLeast(4.5, {
        'text': (BuddyplanColors.slateDark, bg),
        'muted': (BuddyplanColors.mutedSlate, bg),
        'error': (BuddyplanColors.error, bg),
        'success': (BuddyplanColors.success, bg),
        'link': (BuddyplanColors.teal, bg),
        'coral text': (BuddyplanColors.coralText, bg),
      });
    }
    for (final bg in [BuddyplanColors.deepCharcoal, BuddyplanColors.cardDark]) {
      expectAtLeast(4.5, {
        'text': (BuddyplanColors.paleGray, bg),
        'muted': (BuddyplanColors.mutedDark, bg),
        'error': (BuddyplanColors.errorDark, bg),
        'success': (BuddyplanColors.successDark, bg),
        'link': (BuddyplanColors.lightTeal, bg),
        'coral text': (BuddyplanColors.coralTextDark, bg),
      });
    }
    expectAtLeast(4.5, {
      'light done task': (BuddyplanColors.slateDark, BuddyplanColors.tileDone),
      'dark done task': (
        BuddyplanColors.paleGray,
        BuddyplanColors.tileDoneDark
      ),
      'light button': (Colors.white, BuddyplanColors.teal),
      'dark button': (BuddyplanColors.deepCharcoal, BuddyplanColors.lightTeal),
      'dark pressed button': (
        BuddyplanColors.deepCharcoal,
        BuddyplanColors.lightTealPressed
      ),
      'light app bar': (Colors.white, BuddyplanColors.teal),
      'dark app bar': (Colors.white, BuddyplanColors.darkTeal),
      'light danger': (Colors.white, BuddyplanColors.error),
      'dark danger': (BuddyplanColors.deepCharcoal, BuddyplanColors.errorDark),
    });
  });

  test('controls are visible (3:1)', () {
    expectAtLeast(3, {
      'light field outline': (
        BuddyplanColors.controlBorder,
        BuddyplanColors.card
      ),
      'dark field outline': (
        BuddyplanColors.controlBorderDark,
        BuddyplanColors.cardDark
      ),
      'light off switch outline': (
        BuddyplanColors.controlBorder,
        BuddyplanColors.background
      ),
      'dark off switch outline': (
        BuddyplanColors.controlBorderDark,
        BuddyplanColors.deepCharcoal
      ),
      'light off thumb': (
        BuddyplanColors.mutedSlate,
        BuddyplanColors.mutedGray
      ),
      'dark off thumb': (BuddyplanColors.mutedDark, BuddyplanColors.borderDark),
      'light on switch': (BuddyplanColors.teal, BuddyplanColors.card),
      'dark on switch': (BuddyplanColors.lightTeal, BuddyplanColors.cardDark),
      'dark on thumb': (
        BuddyplanColors.deepCharcoal,
        BuddyplanColors.lightTeal
      ),
      'light check on a done task': (
        BuddyplanColors.teal,
        BuddyplanColors.tileDone
      ),
      'dark check on a done task': (
        BuddyplanColors.lightTeal,
        BuddyplanColors.tileDoneDark
      ),
    });
  });
}
