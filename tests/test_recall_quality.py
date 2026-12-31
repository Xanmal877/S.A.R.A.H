"""Recall with known answers: two made-up people, three topics, one right record per question (#98)."""
import os
import tempfile
import unittest
from unittest.mock import patch

from modules.memory import recall
from modules.memory.episodic_memory import EpisodicMemoryStore
from modules.memory.semantic_memory import SemanticMemoryStore

ASKER, OTHER = "discord:ines", "discord:tobias"

# (topic, the asker's value, the other person's value): health, home, work
FACTS = (
    ("dentist", "Dr Okafor on Elm Street", "Dr Brandt near the station"),
    ("doctor", "Dr Lindqvist is the family physician", "Dr Mensah at the walk-in clinic"),
    ("allergy", "allergic to penicillin", "allergic to shellfish"),
    ("medication", "takes levothyroxine every morning", "takes ibuprofen after running"),
    ("blood type", "O negative", "AB positive"),
    ("glasses", "wears reading glasses, plus 1.5", "wears contact lenses for distance"),
    ("exercise", "swims on Tuesdays at the municipal pool", "runs along the canal on Sundays"),
    ("diet", "vegetarian since university", "avoids gluten"),
    ("sleep", "goes to bed around eleven", "is a night owl"),
    ("physiotherapy", "exercises for the left knee twice a week", "stretches for a sore shoulder"),
    ("wifi", "router password is on the fridge magnet", "router sits behind the sofa"),
    ("landlord", "Mr Petrakis collects rent on the first", "Ms Duarte handles the lease"),
    ("rent", "1450 per month", "980 per month"),
    ("cat", "a grey cat called Miso", "a ginger cat called Biscuit"),
    ("spare key", "left with the neighbour Aisha", "hidden in the shed"),
    ("car", "drives a blue Skoda estate", "drives an old red Volvo"),
    ("boiler", "serviced every May by Northgate Heating", "serviced in autumn by a friend"),
    ("bins", "recycling goes out on Wednesday night", "rubbish is collected on Friday"),
    ("garden", "grows tomatoes and basil on the balcony", "keeps an allotment with potatoes"),
    ("insurance", "home policy with Harbour Mutual", "contents cover from Kestrel"),
    ("job", "works as a surveyor for the city", "teaches secondary school chemistry"),
    ("manager", "reports to Priyanka", "reports to the head of science"),
    ("office", "third floor of the Customs House", "staff room next to lab two"),
    ("commute", "takes the number 14 tram", "cycles over the bridge"),
    ("laptop", "work computer is a ThinkPad", "uses a school MacBook"),
    ("salary", "paid on the 25th", "paid at the end of the month"),
    ("holiday allowance", "28 days of annual leave", "school holidays only"),
    ("colleague", "shares a desk with Ruben", "carpools sometimes with Odile"),
    ("language", "learning Portuguese for the Lisbon project", "speaks fluent Danish"),
    ("lunch", "usually a soup from the market stall", "brings sandwiches"),
)
EPISODES = (
    ("had a filling replaced at the dentist", "had a tooth pulled at the dentist"),
    ("got the flu vaccination at the pharmacy", "got a tetanus booster after a cut"),
    ("twisted an ankle on the stairs", "bruised ribs playing football"),
    ("booked an eye test for new glasses", "lost a contact lens in the pool"),
    ("felt dizzy after skipping breakfast", "had a migraine all afternoon"),
    ("signed up for the swimming club", "finished a half marathon"),
    ("picked up the thyroid prescription", "ran out of hay fever tablets"),
    ("cooked a lentil curry for dinner", "baked a gluten free cake"),
    ("slept badly because of the storm", "stayed up marking until two"),
    ("physiotherapist said the knee is improving", "physiotherapist gave a new shoulder stretch"),
    ("the kitchen tap started leaking", "the bathroom window got stuck"),
    ("paid the electricity bill", "disputed the water bill"),
    ("Miso was sick on the carpet", "Biscuit caught a mouse"),
    ("planted basil seedlings on the balcony", "dug up the first potatoes"),
    ("the neighbour borrowed the drill", "lent the ladder to a cousin"),
    ("car failed its inspection on the brakes", "car needed a new battery"),
    ("repainted the hallway pale green", "assembled a bookshelf"),
    ("a parcel went to the wrong flat", "ordered a new mattress"),
    ("the boiler made a banging noise", "bled the radiators"),
    ("hosted a birthday party for Aisha", "visited parents for the weekend"),
    ("presented the harbour survey to the council", "ran the chemistry open evening"),
    ("Priyanka approved the training course", "the headteacher observed a lesson"),
    ("laptop would not connect to the printer", "projector broke during class"),
    ("missed the tram and arrived late", "got a puncture cycling in"),
    ("argued with Ruben about the deadline", "covered a lesson for Odile"),
    ("had a Portuguese lesson with Catarina", "translated a letter from Danish"),
    ("submitted the expense claim for Lisbon", "submitted exam grades"),
    ("measured the flood wall at the north quay", "ordered reagents for the lab"),
    ("was offered a promotion to senior surveyor", "applied to be deputy head"),
    ("office moved to hot desking", "staff meeting ran over by an hour"),
)

# (question, which store, the asker's record it must find: a fact topic or an episode's text)
QUESTIONS = (
    ("Who is my dentist?", "fact", "dentist"),
    ("What am I allergic to?", "fact", "allergy"),
    ("Which medication do I take in the morning?", "fact", "medication"),
    ("What's my blood type?", "fact", "blood type"),
    ("When do I go swimming?", "fact", "exercise"),
    ("How much is the rent?", "fact", "rent"),
    ("What is my cat called?", "fact", "cat"),
    ("Who has the spare keys?", "fact", "spare key"),
    ("When is the recycling collected?", "fact", "bins"),
    ("Who services the boiler?", "fact", "boiler"),
    ("Who do I report to at work?", "fact", "manager"),
    ("Which tram do I take?", "fact", "commute"),
    ("When do I get paid?", "fact", "salary"),
    ("How many days of leave do I get?", "fact", "holiday allowance"),
    ("Which languages am I learning?", "fact", "language"),
    ("Did I get my vaccination?", "episode", "got the flu vaccination at the pharmacy"),
    ("What happened with my ankle?", "episode", "twisted an ankle on the stairs"),
    ("What did the physiotherapist say about my knees?", "episode",
     "physiotherapist said the knee is improving"),
    ("Is the tap still leaking?", "episode", "the kitchen tap started leaking"),
    ("Did I pay the electricity?", "episode", "paid the electricity bill"),
    ("Why did the car fail inspection?", "episode", "car failed its inspection on the brakes"),
    ("What colour did I paint the hallway?", "episode", "repainted the hallway pale green"),
    ("Where did my parcel go?", "episode", "a parcel went to the wrong flat"),
    ("What noise was the boiler making?", "episode", "the boiler made a banging noise"),
    ("When did I plant the basil?", "episode", "planted basil seedlings on the balcony"),
    ("How did the survey presentation go?", "episode", "presented the harbour survey to the council"),
    ("Was my training course approved?", "episode", "Priyanka approved the training course"),
    ("Why could my laptop not print?", "episode", "laptop would not connect to the printer"),
    ("Did I claim my Lisbon expenses?", "episode", "submitted the expense claim for Lisbon"),
    ("Was I offered the promotion?", "episode", "was offered a promotion to senior surveyor"),
)


class RecallQuality(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"SARAH_STATE_DIR": temp.name})
        env.start()
        self.addCleanup(env.stop)
        self.facts, self.episodes = SemanticMemoryStore("sarah"), EpisodicMemoryStore("sarah")
        for topic, mine, theirs in FACTS:
            self.facts.add_fact(topic, mine, person_id=ASKER, source_kind="user_stated")
            self.facts.add_fact(topic, theirs, person_id=OTHER, source_kind="user_stated")
        for mine, theirs in EPISODES:
            self.episodes.record("conversation", mine, person_id=ASKER)
            self.episodes.record("conversation", theirs, person_id=OTHER)

    def first_three(self, question, store):
        source, field = (self.facts, "topic") if store == "fact" else (self.episodes, "content")
        rows = source.retrieve(person_id=ASKER, terms=recall.terms(question), limit=3)
        for row in rows:
            self.assertEqual(row["person_id"], ASKER, question)
        return [row[field] for row in rows]

    def test_the_right_record_is_among_the_first_three(self):
        self.assertEqual((len(FACTS) * 2, len(EPISODES) * 2, len(QUESTIONS)), (60, 60, 30))
        misses = []
        for question, store, right in QUESTIONS:
            found = self.first_three(question, store)
            if right not in found:
                misses.append(f"{question!r} wanted {right!r}, got {found}")
        hits = len(QUESTIONS) - len(misses)
        print(f"\nrecall quality: {hits}/{len(QUESTIONS)} in the first three", *misses, sep="\n  ")
        self.assertGreaterEqual(hits / len(QUESTIONS), 0.85, misses)


if __name__ == "__main__":
    unittest.main()
