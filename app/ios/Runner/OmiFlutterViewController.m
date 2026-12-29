#import <Flutter/Flutter.h>

/// The app's root view controller (Main.storyboard).
///
/// iPhone Duo puts the Dynamic Island, clock, signal and Control Center in a column down one side of
/// the screen. Turning that column off (`UIVerticalBarBehaviorDisabled`) swaps the 84pt side safe
/// area for an 82pt one at the top, yet on the unfolded screen the island and clock stay at the side.
/// So the system's own layout is kept, and this makes sure the side safe area (`MediaQuery.padding`)
/// covers whatever stands there. `OmiPanes` keeps pages out of it.
///
/// `OmiSideRail` puts a page's own controls in the rest of that column, so it is told where the
/// system's items end (`com.omi/side_strip`). A Live Activity makes the island taller.
///
/// Objective-C because the check is for the SDK, which Swift cannot ask about: `compiler(>=6.4)` is
/// also true of Xcode 27.0, whose SDK does not have this API.
@interface OmiFlutterViewController : FlutterViewController
@end

@implementation OmiFlutterViewController {
    NSString *_loggedLayout;
    FlutterMethodChannel *_sideStrip;
    NSNumber *_systemItemsEnd;
}

- (void)viewDidLoad {
    [super viewDidLoad];
    _sideStrip = [FlutterMethodChannel methodChannelWithName:@"com.omi/side_strip"
                                             binaryMessenger:self.binaryMessenger];
    __weak typeof(self) weakSelf = self;
    [_sideStrip setMethodCallHandler:^(FlutterMethodCall *call, FlutterResult result) {
        typeof(self) strongSelf = weakSelf;
        if (![call.method isEqualToString:@"systemItemsEnd"]) return result(FlutterMethodNotImplemented);
        result(strongSelf ? strongSelf->_systemItemsEnd : nil);
    }];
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
    CGFloat end = 0;
    NSMutableArray<NSString *> *occlusions = [NSMutableArray array];
    for (UIViewReservedRegion *region in
         [self.view reservedRegionsOfKind:UIViewReservedRegionKind.occlusionRegionKind]) {
        const CGRect frame = region.frame;
        if (!region.isActive || CGRectIsEmpty(frame)) continue;
        [occlusions addObject:NSStringFromCGRect(frame)];
        // Only what stands at a side edge. Status items lying along the top are 200 by 82 in the corner,
        // and the top safe area covers them.
        if (frame.size.width >= width * 0.35 || frame.size.width > frame.size.height) continue;
        const BOOL atRight = CGRectGetMaxX(frame) >= width - 24;
        const BOOL atLeft = CGRectGetMinX(frame) <= 24;
        if (atRight) right = MAX(right, width - CGRectGetMinX(frame));
        if (atLeft) left = MAX(left, CGRectGetMaxX(frame));
        if (atRight || atLeft) end = MAX(end, CGRectGetMaxY(frame));
    }
    NSNumber *systemItemsEnd = end > 0 ? @(end) : nil;
    if (systemItemsEnd != _systemItemsEnd && ![systemItemsEnd isEqual:_systemItemsEnd]) {
        _systemItemsEnd = systemItemsEnd;
        [_sideStrip invokeMethod:@"systemItemsEnd" arguments:systemItemsEnd];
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
