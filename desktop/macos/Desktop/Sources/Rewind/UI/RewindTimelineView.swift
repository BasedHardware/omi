@preconcurrency import AppKit
@preconcurrency import Foundation
import OmiTheme
@preconcurrency import SwiftUI

struct SearchHighlightOverlay: View {
  let screenshot: Screenshot
  let query: String
  let imageSize: CGSize
  let containerSize: CGSize

  private var displayedSizeAndOffset: (size: CGSize, offset: CGSize) {
    let aspectRatio = imageSize.width / max(imageSize.height, 1)
    let containerAspect = containerSize.width / max(containerSize.height, 1)

    if aspectRatio > containerAspect {
      // Image is wider - fits width
      let displayedWidth = containerSize.width
      let displayedHeight = displayedWidth / aspectRatio
      return (
        size: CGSize(width: displayedWidth, height: displayedHeight),
        offset: CGSize(width: 0, height: (containerSize.height - displayedHeight) / 2)
      )
    } else {
      // Image is taller - fits height
      let displayedHeight = containerSize.height
      let displayedWidth = displayedHeight * aspectRatio
      return (
        size: CGSize(width: displayedWidth, height: displayedHeight),
        offset: CGSize(width: (containerSize.width - displayedWidth) / 2, height: 0)
      )
    }
  }

  var body: some View {
    let matchingBlocks = screenshot.matchingBlocks(for: query)
    let layout = displayedSizeAndOffset

    ZStack {
      ForEach(Array(matchingBlocks.enumerated()), id: \.offset) { _, block in
        let screenRect = block.screenRect(for: CGSize(width: 1, height: 1))  // Normalized

        Rectangle()
          .stroke(Ink.accent, lineWidth: 2)
          .background(Ink.accent.opacity(0.2))
          .frame(
            width: screenRect.width * layout.size.width,
            height: screenRect.height * layout.size.height
          )
          .position(
            x: layout.offset.width + screenRect.midX * layout.size.width,
            y: layout.offset.height + screenRect.midY * layout.size.height
          )
      }
    }
  }
}
