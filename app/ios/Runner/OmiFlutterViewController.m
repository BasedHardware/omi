#import <Flutter/Flutter.h>

/// The app's root view controller (Main.storyboard).
///
/// iPhone Duo puts the clock, signal and Control Center in an 84pt column down one side of the
/// screen, and reports it as a side safe-area inset only. Pages here run to the side edges, so their
/// text went under it. Without the column the same items sit at the top again and the top safe area
/// (`MediaQuery.padding.top`) covers them, as on every other iPhone.
///
/// Objective-C because the check is for the SDK, which Swift cannot ask about: `compiler(>=6.4)` is
/// also true of Xcode 27.0, whose SDK does not have this API. iOS keeps an app built with that SDK
/// clear of the column by itself.
@interface OmiFlutterViewController : FlutterViewController
@end

@implementation OmiFlutterViewController

#if __IPHONE_OS_VERSION_MAX_ALLOWED >= 270100
- (UIVerticalBarBehavior)preferredVerticalBarBehavior API_AVAILABLE(ios(27.1)) {
    return UIVerticalBarBehaviorDisabled;
}
#endif

@end
