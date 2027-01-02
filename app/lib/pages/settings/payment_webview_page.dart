import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:webview_flutter/webview_flutter.dart';

import 'package:omi/env/env.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

class PaymentWebViewPage extends StatefulWidget {
  final String checkoutUrl;
  final String? title;

  /// The account that opened this page; the page closes when another one takes over.
  final int? portalSession;

  /// A checkout page, as opposed to the payment-settings portal.
  final bool isCheckout;
  final VoidCallback? onLoaded;
  final VoidCallback? onPresented;

  const PaymentWebViewPage(
      {super.key,
      required this.checkoutUrl,
      this.title,
      this.portalSession,
      this.isCheckout = false,
      this.onLoaded,
      this.onPresented});

  @override
  State<PaymentWebViewPage> createState() => _PaymentWebViewPageState();
}

class _PaymentWebViewPageState extends State<PaymentWebViewPage> {
  late final WebViewController _controller;
  bool _isLoading = true;
  bool _hasError = false;
  bool _reportedLoaded = false;
  bool _reportedPresented = false;
  final _failedHttpUrls = <String>{};

  bool get _isPortal => widget.portalSession != null && !widget.isCheckout;

  @override
  void initState() {
    super.initState();

    final successUrl = '${Env.apiBaseUrl}v1/payments/success';
    final cancelUrl = '${Env.apiBaseUrl}v1/payments/cancel';

    _controller = WebViewController()
      ..setJavaScriptMode(JavaScriptMode.unrestricted)
      ..setNavigationDelegate(
        NavigationDelegate(
          onProgress: (int progress) {
            if (progress == 100 && mounted) {
              setState(() {
                _isLoading = false;
              });
            }
          },
          onPageStarted: (String url) {
            if (!mounted) return;
            setState(() {
              _isLoading = true;
            });
            _failedHttpUrls.clear();
          },
          onHttpError: (HttpResponseError error) {
            final uri = error.request?.uri ?? error.response?.uri;
            if (uri != null) _failedHttpUrls.add(uri.toString());
          },
          onPageFinished: (String url) {
            final scheme = Uri.tryParse(url)?.scheme;
            if (!mounted || _hasError) return;
            if (_failedHttpUrls.contains(url)) {
              if (_isPortal) setState(() => _hasError = true);
              return;
            }
            if (_reportedLoaded) return;
            if (scheme != 'https' && scheme != 'http') return;
            _reportedLoaded = true;
            widget.onLoaded?.call();
          },
          onWebResourceError: (WebResourceError error) {
            // Sub-resource failures (an analytics pixel, a font) do not break checkout; only a
            // failed page load leaves the reader looking at a blank or broken page.
            if (error.isForMainFrame == false) return;
            Logger.debug('Payment page failed to load: ${error.errorCode} ${error.description}');
            if (!mounted) return;
            setState(() {
              _hasError = true;
              _isLoading = false;
            });
          },
          onNavigationRequest: (NavigationRequest request) {
            if (request.url.startsWith(successUrl)) {
              Logger.debug('Payment successful, closing webview');
              Navigator.of(context).pop(true); // Pop with success result
              return NavigationDecision.prevent;
            }
            if (request.url.startsWith(cancelUrl)) {
              Logger.debug('Payment cancelled, closing webview');
              Navigator.of(context).pop(false); // Pop with cancel result
              return NavigationDecision.prevent;
            }
            return NavigationDecision.navigate;
          },
        ),
      )
      ..loadRequest(Uri.parse(widget.checkoutUrl));
  }

  Future<void> _retry() async {
    setState(() {
      _hasError = false;
      _isLoading = true;
    });
    final current = await _controller.currentUrl();
    if (current == null || current.isEmpty || current == 'about:blank') {
      await _controller.loadRequest(Uri.parse(widget.checkoutUrl));
    } else {
      await _controller.reload();
    }
  }

  @override
  Widget build(BuildContext context) {
    // Pop on build if the server-driven visibility flag is off, in case any
    // caller reached here through a stale route.
    final usage = context.watch<UsageProvider>();
    if (!usage.showSubscriptionUI || (widget.portalSession != null && usage.accountSession != widget.portalSession)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && ModalRoute.of(context)?.isCurrent == true) Navigator.of(context).pop(false);
      });
      return const SizedBox.shrink();
    }

    if (!_reportedPresented && widget.onPresented != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted ||
            _reportedPresented ||
            ModalRoute.of(context)?.isCurrent != true ||
            !context.read<UsageProvider>().showSubscriptionUI) {
          return;
        }
        _reportedPresented = true;
        widget.onPresented?.call();
      });
    }

    return Scaffold(
      appBar: OmiPageBar(
        isStep: true,
        // A pushed page: back, not close. It reports "not completed" like the cancel URL does.
        leading: OmiBackButton(onPressed: () => Navigator.of(context).pop(false)),
        title: Text(widget.title ?? context.l10n.completeYourUpgrade),
      ),
      body: Stack(
        children: [
          WebViewWidget(controller: _controller),
          if (_hasError)
            Positioned.fill(
              child: ColoredBox(
                color: OmiColors.surface0,
                child: OmiErrorState(
                  message: _isPortal ? context.l10n.couldNotOpenPaymentSettings : context.l10n.couldNotLoadCheckout,
                  onRetry: _retry,
                ),
              ),
            )
          else if (_isLoading)
            const Center(child: OmiSpinner(size: OmiSpinnerSize.large)),
        ],
      ),
    );
  }
}
