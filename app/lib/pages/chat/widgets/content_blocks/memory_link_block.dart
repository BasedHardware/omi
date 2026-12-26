import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/schema/chat_content_block.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/pages/memories/widgets/memory_dialog.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

import 'chat_block_chrome.dart';

/// Renders a `memoryLink` block.
///
/// Resolves against the shared memory view and refreshes a missing reference,
/// including when chat saves a memory after the view was loaded. A bounded or
/// failed collection read cannot establish that an individual memory was
/// deleted, so an unresolved reference keeps its card and a tap reads again.
class MemoryLinkBlock extends StatefulWidget {
  const MemoryLinkBlock({super.key, required this.block});

  final MemoryLinkContentBlock block;

  @override
  State<MemoryLinkBlock> createState() => _MemoryLinkBlockState();
}

class _MemoryLinkBlockState extends State<MemoryLinkBlock> {
  bool _opening = false;
  int _requestGeneration = 0;

  Memory? _resolve(MemoriesProvider provider) {
    for (final memory in provider.memories) {
      if (memory.id == widget.block.memoryId) return memory;
    }
    return null;
  }

  @override
  void initState() {
    super.initState();
    _scheduleHydration();
  }

  @override
  void didUpdateWidget(covariant MemoryLinkBlock oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.block.memoryId != widget.block.memoryId) {
      _scheduleHydration();
    }
  }

  void _scheduleHydration() {
    final generation = ++_requestGeneration;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || generation != _requestGeneration) return;
      final provider = context.read<MemoriesProvider>();
      // The provider owns the session-scoped automatic attempt budget and load
      // coalescing. Rebuilding a missing card must not start a polling loop.
      if (_resolve(provider) == null && provider.consumeHydrationAsk(widget.block.memoryId)) {
        unawaited(provider.loadMemories());
      }
    });
  }

  Future<void> _open(MemoriesProvider provider) async {
    var memory = _resolve(provider);
    if (memory == null) {
      setState(() => _opening = true);
      await provider.loadMemories();
      if (!mounted) return;
      setState(() => _opening = false);
      memory = _resolve(provider);
    }
    if (memory != null) {
      await showMemoryDialog(context, provider, memory: memory);
      return;
    }
    OmiFeedback.error(
      context,
      context.l10n.couldNotLoadMemories,
      actionLabel: context.l10n.tryAgain,
      onAction: () {
        if (mounted) _open(provider);
      },
      icon: Icons.cloud_off_rounded,
    );
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Consumer<MemoriesProvider>(
      builder: (context, provider, _) {
        return ChatBlockLinkCard(
          key: Key('chat-block-memoryLink-${widget.block.id}'),
          icon: Icons.psychology_outlined,
          label: l10n.chatBlockMemory,
          summary: widget.block.summary,
          actionTitle: l10n.chatBlockOpenInMemories,
          actionKey: Key('chat-block-memoryLink-${widget.block.id}-open'),
          isOpening: _opening,
          onAction: () => unawaited(_open(provider)),
        );
      },
    );
  }
}
