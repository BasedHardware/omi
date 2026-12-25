import 'package:flutter/material.dart';

import 'package:omi/backend/schema/app.dart';

// Custom notification class to communicate with parent widgets
class SelectAppNotification extends Notification {
  final App app;

  SelectAppNotification(this.app);
}
