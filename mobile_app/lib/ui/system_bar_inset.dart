import 'package:flutter/material.dart';

/// Keeps the whole app clear of the system navigation bar (REQ-MOB-071).
///
/// Android draws apps edge to edge, so without this a screen's bottom
/// buttons end up behind the gesture or button bar. Placed once around the
/// navigator (MaterialApp.builder), it covers every screen, sheet, dialog and
/// slideshow: the bar's area is filled with the background colour, and the
/// app below sees no bottom or side padding, so nothing pads twice.
/// The top is left to the app bars, which already handle the status bar.
class SystemBarInset extends StatelessWidget {
  const SystemBarInset({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    // padding (not viewPadding) shrinks to zero while the keyboard covers
    // the bar, so there is no gap above the keyboard
    final inset = EdgeInsets.only(
      left: media.padding.left,
      right: media.padding.right,
      bottom: media.padding.bottom,
    );
    return ColoredBox(
      color: Theme.of(context).scaffoldBackgroundColor,
      child: Padding(
        padding: inset,
        child: MediaQuery(
          data: media.copyWith(
            padding: media.padding.copyWith(left: 0, right: 0, bottom: 0),
            viewPadding:
                media.viewPadding.copyWith(left: 0, right: 0, bottom: 0),
          ),
          child: child,
        ),
      ),
    );
  }
}
