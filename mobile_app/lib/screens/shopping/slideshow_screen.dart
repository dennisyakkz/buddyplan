import 'package:flutter/material.dart';

import '../../shopping/shopping.dart';
import 'shopping_photo.dart';

/// One item per screen, with 'Nog X artikelen' and '<i> van <n>' always in
/// view (REQ-MOB-094).
class SlideshowScreen extends StatefulWidget {
  final ShoppingTaskView view;
  final int startIndex;
  final Future<void> Function(ShoppingItem item, String? state) onMark;
  final Future<void> Function()? onComplete;

  const SlideshowScreen({
    super.key,
    required this.view,
    required this.startIndex,
    required this.onMark,
    this.onComplete,
  });

  @override
  State<SlideshowScreen> createState() => _SlideshowScreenState();
}

class _SlideshowScreenState extends State<SlideshowScreen> {
  late final PageController _pages =
      PageController(initialPage: widget.startIndex);
  late int _index = widget.startIndex;

  List<ShoppingItem> get _items => widget.view.items;
  int get _open => _items.where((i) => i.isOpen).length;

  Future<void> _mark(String? state) async {
    final item = _items[_index];
    await widget.onMark(item, state);
    if (!mounted) return;
    setState(() {});
    if (state == null) return;
    final next = nextOpenIndex(_items, _index);
    if (next != null) {
      _pages.animateToPage(next,
          duration: const Duration(milliseconds: 300), curve: Curves.easeOut);
    }
  }

  @override
  void dispose() {
    _pages.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    final done = _open == 0;
    return Scaffold(
      appBar: AppBar(
        title: Text(done ? 'Alles gedaan!' : openCountText(_open)),
        actions: [
          Center(
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16),
              child: Text(positionText(_index, _items.length),
                  style: text.titleMedium),
            ),
          ),
        ],
      ),
      body: done
          ? _allDone(context)
          : PageView.builder(
              controller: _pages,
              itemCount: _items.length,
              onPageChanged: (i) => setState(() => _index = i),
              itemBuilder: (context, i) => _page(context, _items[i]),
            ),
    );
  }

  Widget _page(BuildContext context, ShoppingItem item) {
    final text = Theme.of(context).textTheme;
    final scheme = Theme.of(context).colorScheme;
    final canMark = widget.view.canMark;
    return Padding(
      padding: const EdgeInsets.all(16),
      child: Column(
        children: [
          Expanded(
            child: LayoutBuilder(
              builder: (_, c) => ShoppingPhoto(
                url: item.photoUrl,
                size: c.biggest.shortestSide,
              ),
            ),
          ),
          const SizedBox(height: 16),
          Text(item.name,
              textAlign: TextAlign.center,
              style:
                  text.headlineMedium?.copyWith(fontWeight: FontWeight.bold)),
          const SizedBox(height: 4),
          Text(
            [quantityText(item.quantity), if (item.note.isNotEmpty) item.note]
                .join(' · '),
            textAlign: TextAlign.center,
            style: text.titleLarge,
          ),
          const SizedBox(height: 20),
          if (canMark && item.isOpen)
            Row(
              children: [
                Expanded(
                  child: OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                        minimumSize: const Size.fromHeight(64)),
                    onPressed: () => _mark('missing'),
                    icon: const Icon(Icons.close),
                    label: const Text('Niet gevonden',
                        style: TextStyle(fontSize: 18)),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: FilledButton.icon(
                    style: FilledButton.styleFrom(
                        minimumSize: const Size.fromHeight(64)),
                    onPressed: () => _mark('picked'),
                    icon: const Icon(Icons.shopping_basket),
                    label:
                        const Text('In mandje', style: TextStyle(fontSize: 18)),
                  ),
                ),
              ],
            ),
          if (!item.isOpen)
            Column(
              children: [
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(
                        item.mark == 'picked'
                            ? Icons.check_circle
                            : Icons.cancel,
                        color: item.mark == 'picked'
                            ? scheme.primary
                            : scheme.error,
                        size: 32),
                    const SizedBox(width: 8),
                    Text(item.mark == 'picked' ? 'In mandje' : 'Niet gevonden',
                        style: text.titleLarge),
                  ],
                ),
                if (canMark)
                  TextButton(
                      onPressed: () => _mark(null),
                      child: const Text('Toch niet')),
              ],
            ),
        ],
      ),
    );
  }

  Widget _allDone(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.celebration,
                size: 96, color: Theme.of(context).colorScheme.primary),
            const SizedBox(height: 16),
            Text('Alles gedaan!', style: text.headlineLarge),
            const SizedBox(height: 24),
            if (widget.onComplete != null && widget.view.canMark)
              FilledButton.icon(
                style: FilledButton.styleFrom(minimumSize: const Size(240, 64)),
                onPressed: () async {
                  Navigator.of(context).pop();
                  await widget.onComplete!();
                },
                icon: const Icon(Icons.check),
                label:
                    const Text('Taak afmelden', style: TextStyle(fontSize: 18)),
              ),
          ],
        ),
      ),
    );
  }
}
