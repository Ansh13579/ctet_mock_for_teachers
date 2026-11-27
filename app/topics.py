"""Syllabus topic groups used to vary retrieval within a test section.

These groups guide sampling; they do not certify complete syllabus coverage or
that the current PDF library contains sufficient evidence for every topic.
"""

FOCI = {
    ('cdp', 'development'): (
        'development learning principles heredity environment Piaget Kohlberg Vygotsky child centred progressive education',
        'socialization teacher parents peers intelligence multidimensional intelligence language thought',
        'gender social construct individual differences diversity assessment for learning assessment of learning readiness critical thinking',
    ),
    ('cdp', 'inclusion'): (
        'inclusive education disadvantaged deprived learners learning difficulties disabilities talented creative gifted learners',
    ),
    ('cdp', 'learning'): (
        'children thinking learning social activity problem solving scientific investigation alternative conceptions errors',
        'cognition emotions motivation learning personal environmental factors school performance',
    ),
    ('hindi', 'pedagogy'): (
        'language learning acquisition listening speaking communication contextual grammar',
        'multilingual classroom language difficulties errors disorders teaching materials remedial teaching',
        'reading writing language skills comprehension proficiency assessment evaluation',
    ),
    ('english', 'pedagogy'): (
        'language learning acquisition listening speaking communication contextual grammar',
        'multilingual classroom language difficulties errors disorders teaching materials remedial teaching',
        'reading writing language skills comprehension proficiency assessment evaluation',
    ),
    ('sst', 'content'): (
        'history earliest societies first farmers herders cities early states new ideas first empire distant lands culture science',
        'geography earth solar system globe environment air water settlements transport communication',
        'social political life diversity government local government making a living state government',
        'history new kings kingdoms Delhi sultans architecture empires social change regional cultures',
        'geography natural human resources agriculture environment',
        'social political life media gender social justice marginalised equality',
        'history Company power rural life colonialism tribal societies revolt 1857 women reform caste nationalist movement independence',
        'social political life democracy constitution parliamentary government judiciary',
    ),
    ('sst', 'pedagogy'): (
        'nature social science classroom activities discourse discussion',
        'critical thinking enquiry empirical evidence primary secondary sources',
        'social science project work investigation classroom processes',
        'social science evaluation assessment problems of teaching',
    ),
    ('math', 'pedagogy'): (
        'nature mathematics logical thinking children reasoning mathematical language curriculum',
        'community mathematics evaluation formal informal assessment remedial teaching',
        'children mathematical errors error analysis teaching problems diagnostic remedial teaching',
    ),
    ('evs', 'content'): (
        'family friends relationships work play animals plants',
        'food shelter water everyday environment',
        'travel things we make and do materials community work',
    ),
    ('evs', 'pedagogy'): (
        'concept scope significance integrated EVS science social science environmental education',
        'EVS activities observation experimentation practical work discussion teaching materials',
        'EVS learning principles assessment continuous comprehensive evaluation teaching problems',
    ),
    ('science', 'content'): (
        'food sources components cleaning materials daily use',
        'world of living plants animals organisms',
        'moving things motion electric current circuits magnets',
        'natural phenomena natural resources',
    ),
    ('science', 'pedagogy'): (
        'nature structure science aims objectives integrated approach observation experiment discovery inquiry',
        'science innovation teaching materials evaluation cognitive psychomotor affective problems remedial teaching',
    ),
}

MATH_CONTENT = {
    'primary': (
        'numbers addition subtraction multiplication division patterns',
        'geometry shapes spatial understanding solids around us',
        'measurement weight time volume money data handling',
    ),
    'upper': (
        'number system whole numbers negative integers fractions factors multiples',
        'algebra introduction ratio proportion',
        'geometry two dimensional three dimensional shapes symmetry construction ruler protractor compasses',
        'mensuration data handling',
    ),
    'both': (
        'numbers arithmetic operations integers fractions',
        'geometry shapes spatial understanding symmetry construction',
        'measurement time money mensuration data patterns algebra ratio proportion',
    ),
}

STAGES = {'primary': 'primary classes I to V ages 6 to 11', 'upper': 'upper primary classes VI to VIII ages 11 to 14', 'both': 'elementary classes I to VIII ages 6 to 14'}


def batch_focus(section, batch_number):
    """Return a different allowed focus for successive five-question batches."""
    topics = MATH_CONTENT.get(section.level, MATH_CONTENT['both']) if (section.subject, section.component) == ('math', 'content') else FOCI.get((section.subject, section.component), (section.topic,))
    return topics[(batch_number - 1) % len(topics)]


def retrieval_query(section, batch_number):
    # Keep the narrow topic first. The full section scope stays in the prompt;
    # adding it here would drown each focus in the same broad OR query again.
    return f'{batch_focus(section, batch_number)} {section.component} {STAGES[section.level]}'
