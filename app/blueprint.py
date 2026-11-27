from dataclasses import dataclass, replace
from .models import TestRequest

LABELS = {'cdp': 'Child Development & Pedagogy', 'hindi': 'हिन्दी', 'sst': 'Social Studies', 'english': 'English', 'math': 'Mathematics', 'evs': 'Environmental Studies', 'science': 'Science'}


@dataclass(frozen=True)
class Section:
    subject: str
    component: str
    count: int
    topic: str
    passage_type: str = ''
    level: str = 'both'


def language(subject):
    # Hindi is Language I; English is Language II in this application's full mocks.
    if subject == 'hindi':
        return [Section(subject, 'comprehension', 10, 'Hindi unseen prose comprehension inference grammar', 'prose'), Section(subject, 'comprehension', 5, 'Hindi unseen poem comprehension inference', 'poem'), Section(subject, 'pedagogy', 15, 'language acquisition multilingual classroom language skills assessment remedial teaching')]
    return [Section(subject, 'comprehension', 8, 'English unseen prose comprehension inference', 'prose'), Section(subject, 'comprehension', 7, 'English unseen prose grammar vocabulary comprehension', 'prose'), Section(subject, 'pedagogy', 15, 'language acquisition listening speaking reading writing assessment remedial teaching')]


def uptet_language(subject):
    name = LABELS[subject]
    return [Section(subject, 'comprehension', 5, f'{name} unseen passage comprehension', 'prose'),
            Section(subject, 'content', 10, f'{name} grammar vocabulary and usage'),
            Section(subject, 'pedagogy', 15, f'{name} language learning and teaching')]


def plan(request: TestRequest):
    cdp = [Section('cdp', 'development', 15, 'child development heredity environment Piaget Kohlberg Vygotsky intelligence gender assessment'), Section('cdp', 'inclusion', 5, 'inclusive education disadvantaged learners disabilities creativity gifted learners'), Section('cdp', 'learning', 10, 'learning pedagogy motivation cognition emotion constructivism errors')]
    if request.mode == 'subject':
        count = request.count
        if request.subject == 'cdp':
            inclusion = max(1, round(count / 6))
            development = count // 2
            return [Section('cdp', 'development', development, cdp[0].topic), Section('cdp', 'inclusion', inclusion, cdp[1].topic), Section('cdp', 'learning', count-development-inclusion, cdp[2].topic)]
        if request.subject in ('hindi', 'english'):
            comprehension = count // 2
            if request.subject == 'hindi':
                reading = [Section('hindi', 'comprehension', min(comprehension, 10), 'Hindi unseen prose reading comprehension', 'prose')]
                if comprehension > 10:
                    reading.append(Section('hindi', 'comprehension', comprehension-10, 'Hindi unseen poem reading comprehension', 'poem'))
                return reading + [Section('hindi', 'pedagogy', count-comprehension, language('hindi')[-1].topic)]
            return [Section('english', 'comprehension', comprehension, 'English unseen prose reading comprehension', 'prose'), Section('english', 'pedagogy', count-comprehension, language('english')[-1].topic)]
        pedagogy = round(count / 3) if request.subject in ('sst', 'science') else count // 2
        return [Section(request.subject, 'content', count-pedagogy, f'{LABELS[request.subject]} NCERT elementary content'), Section(request.subject, 'pedagogy', pedagogy, f'{LABELS[request.subject]} classroom teaching enquiry assessment remedial teaching')]
    language_plan = uptet_language if request.exam_type == 'UPTET' else language
    sections = cdp + language_plan('hindi') + language_plan('english')
    if request.mode == 'paper1':
        sections += [Section('math', 'content', 15, 'primary mathematics numbers operations fractions geometry measurement money time data patterns', level='primary'), Section('math', 'pedagogy', 15, 'primary mathematics pedagogy error analysis assessment community maths'), Section('evs', 'content', 15, 'primary EVS family friends food shelter water travel things we make and do'), Section('evs', 'pedagogy', 15, 'integrated EVS observation activities experiments discussion assessment')]
    elif request.mode == 'paper2_sst':
        sections += [Section('sst', 'content', 40, 'NCERT class 6 7 8 history geography social political life constitution resources'), Section('sst', 'pedagogy', 20, 'social science critical thinking primary secondary sources inquiry classroom discussion projects assessment')]
    else:
        sections += [Section('math', 'content', 20, 'upper primary mathematics integers fractions algebra ratio proportion geometry mensuration data', level='upper'), Section('math', 'pedagogy', 10, 'mathematics teaching logical thinking community mathematics evaluation remedial teaching'), Section('science', 'content', 20, 'elementary science food materials living world motion electricity magnets natural phenomena resources'), Section('science', 'pedagogy', 10, 'science inquiry experiment observation discovery teaching aids assessment')]
    return [replace(section, level='primary' if request.mode == 'paper1' else 'upper') for section in sections]


def title(request):
    if request.mode == 'subject':
        return f'{LABELS[request.subject]} · {request.count} questions'
    paper = {'paper1': 'Paper I · Full mock', 'paper2_sst': 'Paper II · Social Studies',
             'paper2_science': 'Paper II · Mathematics & Science'}[request.mode]
    return f'{request.exam_type} {paper}'
