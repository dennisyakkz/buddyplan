import 'package:flutter/material.dart';

/// Buddyplan brandbook design tokens: the palette shared with the dashboards and the Echo Show OS
/// (REQ-MOB-070, REQ-DSH-045). Every pair the app draws meets the contrast rules of REQ-DSH-044
/// (test/theme_contrast_test.dart).
class BuddyplanColors {
  BuddyplanColors._();

  // Brand
  static const teal = Color(0xFF2C6A6B);
  static const darkTeal = Color(0xFF1F4A4B);
  static const coral = Color(0xFFD8745E); // fill without text only
  static const coralText =
      Color(0xFFB5533F); // coral as text, or a coral button with white text

  // Light mode
  static const background = Color(0xFFF7FAFC);
  static const card = Color(0xFFFFFFFF);
  static const slateDark = Color(0xFF2D3748);
  static const mutedSlate = Color(0xFF5A6A7E);
  static const mutedGray = Color(0xFFE2E8F0);
  static const controlBorder = Color(0xFF7B8BA0);
  static const error = Color(0xFFC53030);
  static const success = Color(0xFF276749);
  static const tileDone = Color(0xFFEDF2F7);

  // Dark mode
  static const deepCharcoal = Color(0xFF1A202C);
  static const cardDark = Color(0xFF2D3748);
  static const paleGray = Color(0xFFEDF2F7);
  static const mutedDark = Color(0xFFA0AEC0);
  static const borderDark = Color(0xFF4A5568);
  static const controlBorderDark = Color(0xFF8090A6);
  static const lightTeal =
      Color(0xFF4FB3B3); // primary in dark mode, with deepCharcoal labels
  static const lightTealPressed = Color(0xFF3D9A9A);
  static const errorDark = Color(0xFFFC8181);
  static const successDark = Color(0xFF68D391);
  static const coralTextDark = Color(0xFFE8957F);
  static const tileDoneDark = Color(0xFF4A5568);

  /// 40% teal on white — completed / placeholder state (brandbook §1).
  static const tealStructure40 = Color(0x99759B9C);

  static const borderRadius = 12.0;
}
