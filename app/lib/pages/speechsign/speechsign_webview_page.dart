import 'package:flutter/material.dart';
import 'package:webview_flutter/webview_flutter.dart';

class SpeechSignWebViewPage extends StatefulWidget {
  final String url;
  final String title;

  const SpeechSignWebViewPage({super.key, this.url = 'https://speechsign.vercel.app', this.title = 'SpeechSign'});

  @override
  State<SpeechSignWebViewPage> createState() => _SpeechSignWebViewPageState();
}

class _SpeechSignWebViewPageState extends State<SpeechSignWebViewPage> {
  late final WebViewController _controller;
  late final String _allowedHost;
  bool _isLoading = true;

  @override
  void initState() {
    super.initState();
    _allowedHost = Uri.parse(widget.url).host;
    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setNavigationDelegate(
        NavigationDelegate(
          onPageFinished: (_) {
            if (mounted) setState(() => _isLoading = false);
          },
          onWebResourceError: (_) {
            if (mounted) setState(() => _isLoading = false);
          },
          onNavigationRequest: (NavigationRequest request) {
            final uri = Uri.tryParse(request.url);
            final isAllowedHost = uri != null && uri.host == _allowedHost;
            final isAllowedScheme = uri != null && (uri.scheme == 'https' || uri.scheme == 'http');
            if (isAllowedHost && isAllowedScheme) {
              return NavigationDecision.navigate;
            }
            return NavigationDecision.prevent;
          },
        ),
      )
      ..loadRequest(Uri.parse(widget.url));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(widget.title)),
      body: Stack(
        children: [
          WebViewWidget(controller: _controller),
          if (_isLoading) const Center(child: CircularProgressIndicator()),
        ],
      ),
    );
  }
}
