// Finds one saved person by id. A conversation's header asks once per transcript
// line, so the saved people are decoded once per write, never per call.
part of 'preferences.dart';

Object? _peopleByIdSource;
Map<String, Person> _peopleById = const {};

extension SavedPeoplePreferences on SharedPreferencesUtil {
  Person? getPersonById(String id) {
    // Every write stores a new list object, so the same object means the same people.
    final source = SharedPreferencesUtil._preferences?.get('cachedPeople');
    if (!identical(source, _peopleByIdSource)) {
      final byId = <String, Person>{};
      for (final person in cachedPeople) {
        byId.putIfAbsent(person.id, () => person);
      }
      _peopleById = byId;
      _peopleByIdSource = source;
    }
    return _peopleById[id];
  }
}
