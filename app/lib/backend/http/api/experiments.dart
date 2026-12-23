import 'dart:convert';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/experiments_wire.g.dart' as wire;
import 'package:omi/env/env.dart';

/// The arms the server assigned this account for the experiments this build can show
/// (`POST /v1/experiments/assignments`). The server assigns, stores and records the exposure.
class ExperimentsApi {
  const ExperimentsApi({this.send});

  final ApiSend? send;

  Future<ApiResult<List<wire.GeneratedExperimentAssignment>>> getAssignments(List<String> keys) => executeApi(
        request: ApiRequest(
          url: '${Env.apiBaseUrl}v1/experiments/assignments',
          method: 'POST',
          body: jsonEncode({'keys': keys}),
        ),
        send: send,
        decode: (body) {
          final row = jsonDecode(body);
          if (row is! Map<String, dynamic>) throw const FormatException('invalid experiments response');
          return wire.GeneratedExperimentAssignmentsResponse.fromJson(row).assignments;
        },
      );
}
