import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:webview_flutter/webview_flutter.dart';

import '../../shopping/shopping.dart';

/// What the user picked on the store's website: the image's address and its
/// description on the page.
class PickedImage {
  final String url;
  final String description;

  const PickedImage(this.url, this.description);
}

/// The store's search page in a browser view, with 'Gebruik deze' on every
/// image of at least 80 by 80 pixels (REQ-MOB-097). It knows nothing of the
/// page's structure beyond that.
class StoreWebScreen extends StatefulWidget {
  final Store store;
  final String query;

  const StoreWebScreen({super.key, required this.store, required this.query});

  @override
  State<StoreWebScreen> createState() => _StoreWebScreenState();
}

class _StoreWebScreenState extends State<StoreWebScreen> {
  late final WebViewController _controller;
  bool _failed = false;
  int _progress = 0;

  @override
  void initState() {
    super.initState();
    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..addJavaScriptChannel('BuddyplanPick', onMessageReceived: _onPick)
      ..setNavigationDelegate(NavigationDelegate(
        onProgress: (p) => setState(() => _progress = p),
        onPageStarted: (_) => setState(() => _failed = false),
        onPageFinished: (_) => _controller.runJavaScript(pickScript),
        onWebResourceError: (error) {
          if (error.isForMainFrame ?? true) setState(() => _failed = true);
        },
      ))
      ..loadRequest(Uri.parse(widget.store.searchFor(widget.query)));
  }

  void _onPick(JavaScriptMessage message) {
    try {
      final data = jsonDecode(message.message) as Map<String, dynamic>;
      final url =
          largestImage(data['src'] as String? ?? '', data['srcset'] as String?);
      final base = Uri.parse(data['page'] as String? ?? '');
      final absolute = base.resolve(url).toString();
      Navigator.of(context).pop(
          PickedImage(absolute, (data['description'] as String? ?? '').trim()));
    } catch (_) {
      // a malformed message: ignore it
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text('Foto zoeken bij ${widget.store.name}'),
        leading: IconButton(
          icon: const Icon(Icons.close),
          tooltip: 'Sluiten',
          onPressed: () => Navigator.of(context).pop(),
        ),
        bottom: _progress < 100
            ? PreferredSize(
                preferredSize: const Size.fromHeight(3),
                child: LinearProgressIndicator(value: _progress / 100),
              )
            : null,
      ),
      body: _failed
          ? Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text('De website van ${widget.store.name} laadt nu niet',
                        textAlign: TextAlign.center),
                    const SizedBox(height: 12),
                    OutlinedButton(
                      onPressed: () => _controller.reload(),
                      child: const Text('Opnieuw'),
                    ),
                  ],
                ),
              ),
            )
          : WebViewWidget(controller: _controller),
    );
  }
}

/// Places a 'Gebruik deze' button over every image of at least 80 by 80
/// pixels, in a layer of its own so the page's links don't get the tap, and
/// keeps them in place while the page scrolls, loads more or searches again.
const pickScript = r'''
(function () {
  if (window.__buddyplan) return;
  window.__buddyplan = true;
  var layer = document.createElement('div');
  layer.style.cssText = 'position:absolute;top:0;left:0;width:0;height:0;z-index:2147483647;';
  document.body.appendChild(layer);
  var buttons = new Map();
  function describe(img) {
    var text = img.alt || img.title || '';
    if (!text) {
      var link = img.closest('a,[aria-label]');
      if (link) text = link.getAttribute('aria-label') || link.getAttribute('title') || '';
    }
    // no description on the image: the title in the product card around it
    for (var el = img.parentElement, depth = 0; !text && el && depth < 5; el = el.parentElement, depth++) {
      var h = el.querySelector('h1,h2,h3,h4,h5,[class*="title" i],[class*="name" i]');
      if (h && h.innerText) text = h.innerText.trim().split('\n')[0];
    }
    return text.slice(0, 80);
  }
  function pick(img, e) {
    e.preventDefault();
    e.stopPropagation();
    BuddyplanPick.postMessage(JSON.stringify({
      src: img.currentSrc || img.src,
      srcset: img.getAttribute('srcset') || img.getAttribute('data-srcset') || '',
      description: describe(img),
      page: location.href
    }));
  }
  function update() {
    var seen = new Set();
    var imgs = document.images;
    for (var i = 0; i < imgs.length; i++) {
      var img = imgs[i];
      var r = img.getBoundingClientRect();
      if (r.width < 80 || r.height < 80 || !(img.currentSrc || img.src)) continue;
      seen.add(img);
      var b = buttons.get(img);
      if (!b) {
        b = document.createElement('button');
        b.textContent = 'Gebruik deze';
        b.style.cssText = 'position:absolute;padding:8px 12px;border:0;border-radius:18px;white-space:nowrap;' +
          'background:#2C6A6B;color:#fff;font:600 14px sans-serif;box-shadow:0 2px 6px rgba(0,0,0,.35);';
        b.addEventListener('pointerdown', function (e) { e.stopPropagation(); }, true);
        b.addEventListener('click', pick.bind(null, img), true);
        layer.appendChild(b);
        buttons.set(img, b);
      }
      b.style.top = (r.top + window.scrollY + 6) + 'px';
      b.style.left = (r.left + window.scrollX + 6) + 'px';
    }
    buttons.forEach(function (b, img) {
      if (!seen.has(img)) { b.remove(); buttons.delete(img); }
    });
  }
  window.addEventListener('scroll', update, { passive: true });
  window.addEventListener('resize', update);
  setInterval(update, 700);
  update();
})();
''';
