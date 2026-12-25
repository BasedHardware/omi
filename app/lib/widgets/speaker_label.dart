
import 'package:omi/backend/schema/person.dart';

Person? personById(List<Person> people, String? id) {
  if (id == null) return null;
  for (final person in people) {
    if (person.id == id) return person;
  }
  return null;
}
