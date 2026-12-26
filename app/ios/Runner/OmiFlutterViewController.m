#import <Flutter/Flutter.h>

/// The app's root view controller (Main.storyboard).
///
/// iPhone Duo puts the Dynamic Island, clock, signal and Control Center in a column down one side of
/// the screen. Turning that column off (`UIVerticalBarBehaviorDisabled`) swaps the 84pt side safe
/// area for an 82pt one at the top, yet on the unfolded screen the island and clock stay at the side.
/// So the system's own layout is kept, and this makes sure the side safe area (`MediaQuery.padding`)
/// covers whatever stands there. `OmiPanes` keeps pages out of it.
///
/// Objective-C because the check is for the SDK, which Swift cannot ask about: `compiler(>=6.4)` is
/// also true of Xcode 27.0, whose SDK does not have this API.
@interface OmiFlutterViewController : FlutterViewController
@end

@implementation OmiFlutterViewController {
    NSString *_loggedLayout;
}

#if __IPHONE_OS_VERSION_MAX_ALLOWED >= 270100
/// UIKit calls this again when the regions read here change (automatic observation tracking).
- (void)viewDidLayoutSubviews {
    [super viewDidLayoutSubviews];
    if (@available(iOS 27.1, *)) {
        [self coverSideOcclusions];
    }
}

- (void)coverSideOcclusions API_AVAILABLE(ios(27.1)) {
    const CGFloat width = self.view.bounds.size.width;
    CGFloat left = 0;
    CGFloat right = 0;
    NSMutableArray<NSString *> *occlusions = [NSMutableArray array];
    for (UIViewReservedRegion *region in
         [self.view reservedRegionsOfKind:UIViewReservedRegionKind.occlusionRegionKind]) {
        const CGRect frame = region.frame;
        if (!region.isActive || CGRectIsEmpty(frame)) continue;
        [occlusions addObject:NSStringFromCGRect(frame)];
        // Only what stands at a side edge. Status items lying along the top are 200 by 82 in the corner,
        // and the top safe area covers them.
        if (frame.size.width >= width * 0.35 || frame.size.width > frame.size.height) continue;
        if (CGRectGetMaxX(frame) >= width - 24) right = MAX(right, width - CGRectGetMinX(frame));
        if (CGRectGetMinX(frame) <= 24) left = MAX(left, CGRectGetMaxX(frame));
    }

    const UIEdgeInsets safeArea = self.view.safeAreaInsets;
    UIEdgeInsets additional = self.additionalSafeAreaInsets;
    const CGFloat neededLeft = MAX(0, ceil(left - (safeArea.left - additional.left)));
    const CGFloat neededRight = MAX(0, ceil(right - (safeArea.right - additional.right)));
    if (fabs(neededLeft - additional.left) > 0.5 || fabs(neededRight - additional.right) > 0.5) {
        additional.left = neededLeft;
        additional.right = neededRight;
        self.additionalSafeAreaInsets = additional;
    }

    NSString *layout = [NSString stringWithFormat:@"bounds=%@ safeArea=%@ additional=%@ occlusions=[%@]",
                                                  NSStringFromCGRect(self.view.bounds),
                                                  NSStringFromUIEdgeInsets(self.view.safeAreaInsets),
                                                  NSStringFromUIEdgeInsets(self.additionalSafeAreaInsets),
                                                  [occlusions componentsJoinedByString:@", "]];
    if ([layout isEqualToString:_loggedLayout]) return;
    _loggedLayout = layout;
    NSLog(@"[OmiDuoLayout] %@", layout);
}
#endif

@end
