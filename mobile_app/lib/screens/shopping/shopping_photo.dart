import 'dart:io';

import 'package:flutter/material.dart';

import '../../shopping/shopping_cache.dart';

/// An item's photo from the phone's store of photos, or a shopping-basket
/// pictogram when it has none (REQ-MOB-093).
class ShoppingPhoto extends StatelessWidget {
  final String? url;
  final double size;
  final BoxFit fit;

  const ShoppingPhoto(
      {super.key,
      required this.url,
      this.size = 56,
      this.fit = BoxFit.contain});

  @override
  Widget build(BuildContext context) {
    final placeholder = Icon(Icons.shopping_basket_outlined,
        size: size * 0.6,
        color: Theme.of(context).colorScheme.onSurfaceVariant);
    final box = SizedBox(
      width: size,
      height: size,
      child: url == null
          ? Center(child: placeholder)
          : FutureBuilder<File?>(
              future: ShoppingCache.photoFile(url!),
              builder: (context, snap) {
                final file = snap.data;
                if (file == null) {
                  return Center(
                      child: snap.connectionState == ConnectionState.done
                          ? placeholder
                          : const SizedBox(
                              width: 20,
                              height: 20,
                              child:
                                  CircularProgressIndicator(strokeWidth: 2)));
                }
                return Container(
                  color: Colors.white,
                  child: Image.file(file, fit: fit),
                );
              },
            ),
    );
    return ClipRRect(borderRadius: BorderRadius.circular(8), child: box);
  }
}
