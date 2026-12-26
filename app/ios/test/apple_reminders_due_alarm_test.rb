# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

class AppleRemindersDueAlarmTest < Minitest::Test
  SERVICE = File.read(File.expand_path('../Runner/AppleRemindersService.swift', __dir__), encoding: 'UTF-8')

  def test_all_writers_apply_the_schedule_before_saving
    %w[syncBatchFromJSON addReminder updateReminder completeReminder].each do |name|
      body = SERVICE[/func #{name}\(.*?^    }/m]
      assert_match(/Self\.applyDueDate\(.*?eventStore\.save\(/m, body, name)
    end
    retry_body = SERVICE[/if let reminder = existing\[marker\].*?^                    } else/m]
    assert_match(/Self\.restoreDueAlarm.*?eventStore\.save.*?finish\(reminder\.calendarItemIdentifier\)/m, retry_body)
    assert_includes SERVICE, 'self.addReminder(call: export.call, marker: marker, result: finish)'
  end

  def test_eventkit_alarm_lifecycle
    Dir.mktmpdir('omi-reminder-alarm') do |directory|
      source = File.join(directory, 'AppleRemindersService.swift')
      File.write(source, SERVICE.sub("import Flutter\n", ''))
      binary = File.join(directory, 'alarm-test')
      output, status = Open3.capture2e('swiftc', '-parse-as-library', source,
                                      File.join(__dir__, 'apple_reminders_due_alarm_test.swift'), '-o', binary)
      assert status.success?, output
      output, status = Open3.capture2e(binary)
      assert status.success?, output
    end
  end
end
