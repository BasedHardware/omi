# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

# getHealthSummary's five HealthKit queries call back concurrently. This compiles the
# shipped function against stub queries that finish in parallel, under Thread Sanitizer.
class AppleHealthSummaryMergeTest < Minitest::Test
  SERVICE = File.read(File.expand_path('../Runner/AppleHealthService.swift', __dir__), encoding: 'UTF-8')

  def test_concurrent_results_assemble_one_payload
    function = SERVICE[/^    private func getHealthSummary\(.*?^    }\n/m]
    refute_nil function

    Dir.mktmpdir('omi-health-summary') do |directory|
      source = File.join(directory, 'main.swift')
      binary = File.join(directory, 'health-summary-test')
      File.write(source, <<~SWIFT)
        import Foundation

        struct FlutterMethodCall { let arguments: Any? }
        typealias FlutterResult = (Any?) -> Void
        struct FlutterError { let code: String; let message: String; let details: Any? }

        func later(_ body: @escaping () -> Void) { DispatchQueue.global().async(execute: body) }

        final class Service {
            var heartRate: [String: Any]?

            func run(days: Int, result: @escaping FlutterResult) {
                getHealthSummary(call: FlutterMethodCall(arguments: ["days": days]), result: result)
            }

        #{function}
            func fetchDailySteps(startDate: Date, endDate: Date, completion: @escaping ([[String: Any]], Int) -> Void) {
                later { completion([["steps": 700]], 700) }
            }
            func fetchDailyActiveEnergy(startDate: Date, endDate: Date, completion: @escaping ([[String: Any]], Double) -> Void) {
                later { completion([["calories": 70.0]], 70) }
            }
            func fetchHeartRateStats(startDate: Date, endDate: Date, completion: @escaping ([String: Any]?) -> Void) {
                let stats = heartRate
                later { completion(stats) }
            }
            func fetchDailySleep(startDate: Date, endDate: Date, completion: @escaping ([[String: Any]], Double, [[String: Any]]) -> Void) {
                later { completion([["sleepHours": 8.0]], 8, [["type": "core"]]) }
            }
            func fetchWorkouts(startDate: Date, endDate: Date, completion: @escaping ([[String: Any]]?) -> Void) {
                later { completion(nil) }
            }
        }

        let service = Service()
        let base: Set<String> = [
            "totalSteps", "averageStepsPerDay", "dailySteps", "totalActiveEnergy",
            "averageActiveEnergyPerDay", "dailyActiveEnergy", "sleep", "workoutsCount",
            "workouts", "periodDays", "startDate", "endDate",
        ]
        for round in 0..<200 {
            service.heartRate = round % 2 == 0 ? ["average": 60.0] : nil
            var payload: [String: Any]?
            service.run(days: 7) { value in
                precondition(Thread.isMainThread)
                payload = value as? [String: Any]
            }
            let deadline = Date().addingTimeInterval(5)
            while payload == nil && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.001)) }
            precondition(payload != nil, "getHealthSummary never returned a payload")
            let summary = payload!
            precondition(Set(summary.keys) == (round % 2 == 0 ? base.union(["heartRate"]) : base))
            precondition(summary["totalSteps"] as? Int == 700)
            precondition(summary["averageStepsPerDay"] as? Int == 100)
            precondition(summary["averageActiveEnergyPerDay"] as? Double == 10)
            precondition(summary["workoutsCount"] as? Int == 0)
            precondition((summary["sleep"] as? [String: Any])?["sessionsCount"] as? Int == 1)
        }

        var rejected: Any?
        service.run(days: 366) { rejected = $0 }
        precondition((rejected as? FlutterError)?.code == "invalid_days")
      SWIFT

      output, status = Open3.capture2e('swiftc', '-sanitize=thread', source, '-o', binary)
      assert status.success?, output
      output, status = Open3.capture2e({ 'TSAN_OPTIONS' => 'halt_on_error=1' }, binary)
      assert status.success?, output
    end
  end
end
