"""What a condition and its findings are called in real records (December 30, 2026).

The page names conditions "that your records don't mention yet". It knew them by one name each:
104 of 285 names that hospital exports and notes print were not noticed, so somebody with "Colon
cancer" was asked whether colorectal cancer is worth checking. And the list of typical findings held
words that are none: a normal "Ejection fraction 60%" counted for heart failure, and beside ibuprofen
stood "The app didn't find: NSAID use".
"""
import pytest

import src.analysis.ai_matcher as ai_matcher
from src.analysis import deep_insights
from src.analysis.ai_matcher import AIMatcher
from src.analysis.snowball_engine import CONDITION_DB, SnowballEngine


@pytest.fixture(autouse=True)
def _no_local_model(monkeypatch):
    monkeypatch.setattr(ai_matcher, "call_local_text_model", lambda *a, **k: None)
    monkeypatch.setattr(SnowballEngine, "_discover_conditions", lambda self, corpus, scored: {})


def ranked(**timeline):
    data, _ = deep_insights.compute_deep_insight({"clinical_timeline": timeline}, "snowball", force=True)
    return {condition["id"]: condition for condition in data["ranked_conditions"]}


def named(cond_id, diagnosis):
    engine = SnowballEngine()
    corpus = engine._build_corpus({"diagnoses": [{"name": diagnosis, "status": "Active"}]})
    return engine._is_mentioned(engine._names(cond_id, CONDITION_DB[cond_id]["label"]), corpus)


def symptom(name, *notes):
    return {"symptom_name": name, "episodes": [{"episode_date": "2026-11-02", "description": text} for text in notes]}


# As ICD-10 lists, exports and notes print them.
ALREADY_THERE = {
    "congestive_heart_failure": ["Heart failure, unspecified", "Chronic systolic (congestive) heart failure",
        "HFrEF", "CHF", "Acute on chronic diastolic heart failure"],
    "coronary_artery_disease": ["Atherosclerotic heart disease of native coronary artery without angina pectoris",
        "CAD", "Coronary heart disease", "Ischemic heart disease", "Old myocardial infarction", "S/P CABG x3",
        "S/P PCI with stent to LAD", "NSTEMI 2021", "Stable angina pectoris"],
    "atrial_fibrillation": ["Paroxysmal atrial fibrillation", "Afib", "Unspecified atrial fibrillation", "A-fib"],
    "hypertension": ["Essential (primary) hypertension", "High blood pressure", "HTN",
        "Hypertensive heart disease without heart failure"],
    "copd": ["Chronic obstructive pulmonary disease, unspecified", "Emphysema, unspecified",
        "Chronic obstructive lung disease"],
    "pneumonia": ["Pneumonia, unspecified organism", "Bronchopneumonia"],
    "pulmonary_embolism": ["Other pulmonary embolism without acute cor pulmonale", "Pulmonary embolus",
        "Bilateral pulmonary emboli", "PE"],
    "cirrhosis": ["Unspecified cirrhosis of liver", "Alcoholic cirrhosis of liver without ascites"],
    "diabetes_type_2": ["Type 2 diabetes mellitus without complications", "Diabetes mellitus, type 2",
        "Type II diabetes", "T2DM", "Diabetes mellitus type II", "Type 1 diabetes mellitus", "Diabetes", "DM2",
        "Type 2 DM", "T1DM", "NIDDM", "DM type II"],
    "renal_insufficiency": ["Chronic kidney disease, stage 3a", "CKD stage 3", "Chronic renal insufficiency",
        "End stage renal disease", "ESRD", "Chronic renal disease", "Kidney failure, on dialysis", "Renal failure",
        "Kidney transplant 2019"],
    "hypothyroidism": ["Hypothyroidism, unspecified", "Autoimmune thyroiditis", "Hashimoto's thyroiditis",
        "Postprocedural hypothyroidism", "Underactive thyroid"],
    "hyperthyroidism": ["Thyrotoxicosis with diffuse goiter without thyrotoxic crisis or storm", "Graves' disease",
        "Overactive thyroid", "Thyrotoxicosis, unspecified"],
    "anemia": ["Iron deficiency anemia, unspecified", "Anaemia", "Anemia in chronic kidney disease"],
    "deep_vein_thrombosis": ["Acute embolism and thrombosis of unspecified deep veins of right lower extremity",
        "Deep venous thrombosis", "DVT of left leg"],
    "stroke": ["Cerebral infarction, unspecified", "Cerebrovascular accident (CVA)", "CVA", "Ischemic stroke"],
    "lupus": ["Systemic lupus erythematosus, unspecified", "SLE", "Lupus"],
    "rheumatoid_arthritis": ["Rheumatoid arthritis, unspecified", "Seropositive rheumatoid arthritis", "RA"],
    "sepsis": ["Sepsis, unspecified organism", "Septicemia", "Septic shock"],
    "pancreatitis": ["Acute pancreatitis without necrosis or infection, unspecified"],
    "osteoporosis": ["Age-related osteoporosis without current pathological fracture"],
    "sjogren_syndrome": ["Sicca syndrome, unspecified", "Sjögren's syndrome", "Sjogren syndrome", "Sjögren disease"],
    "celiac_disease": ["Celiac disease", "Coeliac disease", "Celiac sprue", "Gluten enteropathy"],
    "mast_cell_activation": ["Mast cell activation syndrome, unspecified", "MCAS", "Mast cell activation disorder"],
    "postural_orthostatic_tachycardia": ["Postural orthostatic tachycardia syndrome",
        "Postural tachycardia syndrome", "POTS"],
    "ehlers_danlos": ["Ehlers-Danlos syndrome, unspecified", "EDS", "Hypermobile Ehlers-Danlos", "hEDS"],
    "fibromyalgia": ["Fibromyalgia"],
    "chronic_fatigue_syndrome": ["Myalgic encephalomyelitis/chronic fatigue syndrome", "ME/CFS",
        "Chronic fatigue syndrome"],
    "multiple_sclerosis": ["Multiple sclerosis", "MS", "Relapsing remitting multiple sclerosis", "Relapsing-remitting MS", "RRMS"],
    "ankylosing_spondylitis": ["Ankylosing spondylitis of unspecified sites in spine", "Axial spondyloarthritis"],
    "psoriatic_arthritis": ["Other psoriatic arthropathy", "Psoriatic arthritis"],
    "gout": ["Gout, unspecified", "Idiopathic gout, right ankle and foot", "Gouty arthritis"],
    "addison_disease": ["Primary adrenocortical insufficiency", "Addison's disease", "Adrenal insufficiency",
        "Addison disease"],
    "cushing_syndrome": ["Cushing's syndrome, unspecified", "Cushing disease", "Cushing syndrome"],
    "wilson_disease": ["Wilson's disease", "Wilson disease", "Hepatolenticular degeneration"],
    "hemochromatosis": ["Hereditary hemochromatosis", "Hemochromatosis, unspecified"],
    "antiphospholipid_syndrome": ["Antiphospholipid syndrome", "Antiphospholipid antibody syndrome", "APS"],
    "ibd": ["Crohn's disease, unspecified, without complications", "Ulcerative colitis, unspecified",
        "Crohn disease"],
    "irritable_bowel_syndrome": ["Irritable bowel syndrome without diarrhea", "Irritable bowel"],
    "gerd": ["Gastro-esophageal reflux disease without esophagitis", "Gastroesophageal reflux disease",
        "Acid reflux"],
    "asthma": ["Mild intermittent asthma, uncomplicated", "Unspecified asthma"],
    "sleep_apnea": ["Obstructive sleep apnea (adult) (pediatric)", "Sleep apnea, unspecified", "OSA on CPAP",
        "Obstructive sleep apnoea"],
    "depression": ["Major depressive disorder, single episode, unspecified", "MDD", "Depression, unspecified",
        "Major depressive disorder, recurrent, moderate"],
    "vitamin_d_deficiency": ["Vitamin D deficiency, unspecified", "Low vitamin D", "Vitamin D insufficiency"],
    "breast_cancer": ["Malignant neoplasm of unspecified site of right female breast",
        "Invasive ductal carcinoma of breast", "Breast carcinoma",
        "Personal history of malignant neoplasm of breast", "IDC left breast, stage 2", "DCIS, right breast"],
    "lung_cancer": ["Malignant neoplasm of upper lobe, right bronchus or lung", "NSCLC", "Adenocarcinoma of lung",
        "Non-small cell lung carcinoma"],
    "colorectal_cancer": ["Malignant neoplasm of colon, unspecified", "Colon cancer", "Rectal cancer",
        "Malignant neoplasm of sigmoid colon", "Adenocarcinoma of colon"],
    "prostate_cancer": ["Malignant neoplasm of prostate", "Prostate carcinoma", "Prostatic adenocarcinoma",
        "Prostate CA"],
    "pancreatic_cancer": ["Malignant neoplasm of pancreas, unspecified", "Pancreatic ductal adenocarcinoma"],
    "lymphoma": ["Non-Hodgkin lymphoma, unspecified", "Diffuse large B-cell lymphoma", "Hodgkin's disease"],
    "leukemia": ["Chronic lymphocytic leukemia of B-cell type not having achieved remission", "CLL"],
    "multiple_myeloma": ["Multiple myeloma not having achieved remission", "Myeloma"],
    "melanoma": ["Malignant melanoma of skin, unspecified"],
    "thyroid_cancer": ["Malignant neoplasm of thyroid gland", "Papillary thyroid carcinoma", "Thyroid carcinoma"],
    "parkinsons_disease": ["Parkinson's disease without dyskinesia", "Parkinson disease", "Parkinsonism"],
    "dementia": ["Unspecified dementia, unspecified severity", "Alzheimer's disease, unspecified",
        "Alzheimer disease", "Lewy body dementia"],
    "als": ["Amyotrophic lateral sclerosis", "Motor neuron disease, unspecified", "ALS"],
    "myasthenia_gravis": ["Myasthenia gravis without (acute) exacerbation"],
    "guillain_barre": ["Guillain-Barre syndrome", "Guillain-Barré syndrome", "GBS"],
    "epilepsy": ["Epilepsy, unspecified, not intractable", "Seizure disorder"],
    "migraine": ["Migraine, unspecified, not intractable", "Migraines", "Chronic migraine without aura"],
    "meningitis": ["Viral meningitis, unspecified"],
    "aortic_stenosis": ["Nonrheumatic aortic (valve) stenosis", "Aortic valve stenosis", "Severe aortic stenosis"],
    "pericarditis": ["Acute pericarditis, unspecified"],
    "endocarditis": ["Acute and subacute infective endocarditis"],
    "cardiomyopathy": ["Dilated cardiomyopathy", "Hypertrophic cardiomyopathy", "Ischemic cardiomyopathy"],
    "aortic_dissection": ["Dissection of thoracic aorta", "Aortic dissection",
        "Dissection of unspecified site of aorta"],
    "pulmonary_fibrosis": ["Interstitial pulmonary disease, unspecified", "Interstitial lung disease",
        "Idiopathic pulmonary fibrosis", "IPF"],
    "sarcoidosis": ["Sarcoidosis of lung"],
    "tuberculosis": ["Tuberculosis of lung", "Latent tuberculosis", "TB"],
    "pulmonary_hypertension": ["Pulmonary arterial hypertension", "Pulmonary hypertension, unspecified",
        "Primary pulmonary hypertension"],
    "nephrotic_syndrome": ["Nephrotic syndrome with unspecified morphologic changes"],
    "nephrolithiasis": ["Calculus of kidney", "Nephrolithiasis", "Renal stones", "Kidney stone",
        "Calculus of ureter"],
    "polycystic_kidney": ["Polycystic kidney, adult type", "Polycystic kidney disease", "ADPKD"],
    "scleroderma": ["Systemic sclerosis, unspecified", "Scleroderma", "CREST syndrome"],
    "dermatomyositis": ["Dermatopolymyositis, unspecified", "Polymyositis"],
    "vasculitis_anca": ["Granulomatosis with polyangiitis", "Wegener's granulomatosis with renal involvement",
        "Microscopic polyangiitis"],
    "behcet_disease": ["Behcet's disease", "Behçet's disease"],
    "polycythemia_vera": ["Polycythemia vera"],
    "sickle_cell": ["Sickle-cell disease without crisis", "Hb-SS disease without crisis", "Sickle cell anemia"],
    "ttp": ["Thrombotic thrombocytopenic purpura", "TTP"],
    "hemophilia": ["Hereditary factor VIII deficiency", "Hemophilia A"],
    "hiv": ["Human immunodeficiency virus [HIV] disease", "Asymptomatic HIV infection status"],
    "hepatitis_b": ["Chronic viral hepatitis B without delta-agent", "HBV infection"],
    "hepatitis_c": ["Chronic viral hepatitis C", "HCV infection"],
    "lyme_disease": ["Lyme disease, unspecified"],
    "diverticulitis": ["Diverticulitis of large intestine without perforation or abscess without bleeding"],
    "peptic_ulcer": ["Peptic ulcer, site unspecified", "Gastric ulcer, unspecified", "Duodenal ulcer", "PUD"],
    "cholecystitis": ["Acute cholecystitis", "Calculus of gallbladder with chronic cholecystitis"],
    "pheochromocytoma": ["Pheochromocytoma"],
    "hyperparathyroidism": ["Primary hyperparathyroidism"],
    "pcos": ["Polycystic ovarian syndrome", "PCOS"],
    "acromegaly": ["Acromegaly and pituitary gigantism"],
    "diabetes_insipidus": ["Diabetes insipidus"],
    "osteoarthritis": ["Unilateral primary osteoarthritis, right knee", "Degenerative joint disease", "DJD",
        "Arthrosis of knee"],
    "polymyalgia_rheumatica": ["Polymyalgia rheumatica", "PMR"],
    "giant_cell_arteritis": ["Giant cell arteritis with polymyalgia rheumatica", "Temporal arteritis", "GCA"],
    "bipolar_disorder": ["Bipolar disorder, unspecified", "Bipolar affective disorder", "Bipolar I disorder",
        "Bipolar II"],
    "anxiety_disorder": ["Generalized anxiety disorder", "Anxiety disorder, unspecified", "GAD"],
    "amyloidosis": ["Amyloidosis, unspecified"],
    "porphyria": ["Porphyria cutanea tarda"],
    "marfan_syndrome": ["Marfan's syndrome, unspecified", "Marfan syndrome"],
    "hemolytic_uremic_syndrome": ["Hemolytic-uremic syndrome", "HUS"],
    "mastocytosis": ["Systemic mastocytosis"],
}

@pytest.mark.parametrize("cond_id", sorted(ALREADY_THERE))
def test_a_condition_is_noticed_by_every_name_records_have_for_it(cond_id):
    assert [name for name in ALREADY_THERE[cond_id] if not named(cond_id, name)] == []


@pytest.mark.parametrize("cond_id, diagnosis", [
    ("diabetes_type_2", "Diabetes insipidus"),
    ("diabetes_type_2", "Prediabetes"),
    ("diabetes_type_2", "Pre-diabetes"),
    ("diabetes_type_2", "Personal history of gestational diabetes"),
    ("hypertension", "Pulmonary hypertension"),
    ("congestive_heart_failure", "Hypertensive heart disease without heart failure"),
    ("colorectal_cancer", "Benign neoplasm of colon, unspecified"),
    ("colorectal_cancer", "Malignant neoplasm of prostate"),
    ("lung_cancer", "Malignant neoplasm of unspecified site of right female breast"),
    ("breast_cancer", "Benign neoplasm of right breast"),
    ("aortic_stenosis", "Atherosclerosis of aorta and stenosis of left carotid artery"),
    ("renal_insufficiency", "Chronic liver disease and kidney stones"),
    ("aortic_stenosis", "As described in the outside report"),
    ("breast_cancer", "Encounter for screening mammogram for malignant neoplasm of breast"),
    ("prostate_cancer", "Encounter for screening for malignant neoplasm of prostate"),
    ("hepatitis_b", "Need for hepatitis B vaccination"),
    ("stroke", "No evidence of stroke"),
    ("stroke", "Heat stroke"),
    ("renal_insufficiency", "Acute kidney failure, unspecified"),
])
def test_another_condition_is_not_taken_for_it(cond_id, diagnosis):
    assert not named(cond_id, diagnosis)


def test_a_scan_that_begins_with_as_does_not_name_aortic_stenosis():
    """The initials of a condition count where conditions stand, not in a sentence."""
    engine = SnowballEngine()
    corpus = engine._build_corpus({"clinical_timeline": {"imaging": [
        {"modality": "CT", "findings": [{"description": "As compared to 2024, no change."}]}]}})
    for cond_id in ("aortic_stenosis", "ankylosing_spondylitis"):
        assert not engine._is_mentioned(engine._names(cond_id, CONDITION_DB[cond_id]["label"]), corpus)


def test_what_a_relative_had_is_not_the_persons_and_what_the_person_had_is():
    assert not named("colorectal_cancer", "Family history of malignant neoplasm of colon")
    assert not named("breast_cancer", "Mother with breast cancer")
    assert not named("colorectal_cancer", "Colon cancer, father")
    assert not named("colorectal_cancer", "Husband has colon cancer")
    assert named("breast_cancer", "Personal history of malignant neoplasm of breast")


def test_an_illness_a_medicine_is_taken_for_is_known():
    """Somebody who takes levothyroxine for hypothyroidism was asked whether hypothyroidism is worth checking."""
    signs = [symptom("Fatigue"), symptom("Cold intolerance"), symptom("Constipation"), symptom("Dry skin")]
    for reason, known in (("Hypothyroidism", True), ("", False), ("prevention of hypothyroidism", False)):
        found = ranked(symptoms=signs, medications=[{"name": "Levothyroxine", "status": "active", "reason": reason}])["hypothyroidism"]
        assert (found["named"], found["worth_asking"]) == (known, not known), reason


# ── What counts as a finding ─────────────────────────────────

@pytest.mark.parametrize("cond_id, timeline", [
    ("congestive_heart_failure", {"imaging": [{"modality": "Echo", "findings": [{"description": "Ejection fraction 60%"}]}]}),
    ("cardiomyopathy", {"imaging": [{"modality": "MRI", "findings": [{"description": "Hypertrophic facet arthropathy at L4-L5"}]}]}),
    ("stroke", {"diagnoses": [{"name": "Retinal hemorrhage of the left eye"}]}),
    ("colorectal_cancer", {"diagnoses": [{"name": "Adenocarcinoma of the lung"}]}),
    ("breast_cancer", {"imaging": [{"modality": "Mammogram", "findings": [{"description": "Clip from a breast biopsy in 2019"}]}]}),
    ("leukemia", {"imaging": [{"modality": "MRI", "findings": [{"description": "Changes after a bone marrow biopsy"}]}]}),
])
def test_a_word_that_is_no_finding_counts_for_nothing(cond_id, timeline):
    assert cond_id not in ranked(**timeline)


@pytest.mark.parametrize("cond_id, sign, timeline", [
    ("giant_cell_arteritis", "ESR elevated", {"labs": [{"name": "ESR", "value": 88, "flag": "High"}]}),
    ("polymyalgia_rheumatica", "ESR elevated", {"labs": [{"name": "ESR", "value": 88, "flag": "High"}]}),
    ("mastocytosis", "tryptase elevated", {"labs": [{"name": "Tryptase", "value": 41, "flag": "High"}]}),
    ("leukemia", "WBC elevated", {"labs": [{"name": "WBC", "value": 85, "flag": "High"}]}),
    ("peptic_ulcer", "NSAID use", {"medications": [{"name": "Ibuprofen", "status": "active"}]}),
    ("renal_insufficiency", "electrolyte imbalance", {"labs": [{"name": "Potassium", "value": 5.9, "flag": "High"}]}),
    ("congestive_heart_failure", "ejection fraction reduced",
     {"imaging": [{"modality": "Echo", "findings": [{"description": "Reduced ejection fraction, 35%"}]}]}),
    ("lupus", "joint pain", {"symptoms": [symptom("Joint pain")]}),
    ("mast_cell_activation", "urticaria", {"symptoms": [symptom("Hives")]}),
    ("sjogren_syndrome", "dry mouth", {"symptoms": [symptom("Dry mouth")]}),
    ("meningitis", "neck stiffness", {"symptoms": [symptom("Stiff neck")]}),
    ("myasthenia_gravis", "diplopia", {"symptoms": [symptom("Double vision")]}),
    ("als", "dysphagia", {"symptoms": [symptom("Trouble swallowing")]}),
    ("peptic_ulcer", "melena", {"symptoms": [symptom("Black stools")]}),
    ("sleep_apnea", "nocturia", {"symptoms": [symptom("Urinating at night")]}),
    ("giant_cell_arteritis", "visual loss", {"symptoms": [symptom("Vision loss")]}),
    ("hypothyroidism", "cold intolerance", {"symptoms": [symptom("Sensitivity to cold")]}),
    ("depression", "insomnia", {"symptoms": [symptom("Trouble sleeping")]}),
])
def test_a_finding_in_the_records_is_not_said_to_be_missing(cond_id, sign, timeline):
    condition = ranked(**timeline)[cond_id]
    assert sign in condition["matched"] and sign not in condition["missing"]


def test_a_raised_white_count_with_everyday_complaints_does_not_bring_up_leukemia():
    leukemia = ranked(symptoms=[symptom("Fatigue"), symptom("Recurrent infections")],
                      labs=[{"name": "WBC", "value": 12.5, "flag": "High"}])["leukemia"]
    assert leukemia["found_count"] == 3 and not leukemia["worth_asking"]


def test_the_question_is_asked_in_the_words_of_the_log():
    """"My records show malar rash" was no question of somebody who logged a butterfly rash."""
    lupus = ranked(symptoms=[symptom("Butterfly rash"), symptom("Joint pain"), symptom("Sun sensitivity")],
                   labs=[{"name": "ANA", "flag": "Positive"}])["lupus"]
    assert lupus["question"] == ("My records show ANA positive, butterfly rash, sun sensitivity and joint pain. "
                                 "Is Systemic Lupus Erythematosus worth checking?")


def test_no_typical_finding_is_a_word_the_app_cannot_find():
    """Each of these stood under "The app didn't find", whatever the records held."""
    vague = ("family history", "markedly", "mildly", "criteria", "genotype", "count", "risk", "symptoms", "dysfunction",
             "involvement", "phenomena", "responsive", "stabilizer", "anticonvulsant")
    allowed = {"bulbar symptoms", "cognitive dysfunction", "distal joint involvement"}
    found = [(condition["label"], finding) for condition in CONDITION_DB.values() for finding in condition["expected"]
             if any(word in finding.lower() for word in vague) and finding.lower() not in allowed]
    assert found == []


# ── What people write in the log ────────────────────────────

@pytest.mark.parametrize("entry, finding", [
    ("Sweating", "diaphoresis"), ("Cold sweat", "diaphoresis"), ("Fast heartbeat", "tachycardia"),
    ("Pain in my left arm", "left arm pain"), ("Chest pain when breathing in", "pleuritic chest pain"),
    ("Tight chest", "chest tightness"), ("Pressure: chest pressure at night", "chest pain"),
    ("Short of breath climbing stairs", "exertional dyspnea"), ("Short of breath climbing stairs", "dyspnea"),
    ("Shortness of breath when lying down", "orthopnea"), ("Swollen leg", "leg swelling"), ("Swelling in one leg", "unilateral edema"),
    ("Pain in the calf", "calf pain"), ("Coughing up phlegm", "productive cough"), ("Stops breathing at night", "witnessed apneas"),
    ("Wake up tired", "unrefreshing sleep"), ("Can't sleep", "insomnia"), ("Tired all the time", "fatigue"), ("No energy", "fatigue"),
    ("Jaw pain when chewing", "jaw claudication"), ("Headache at the temples", "temporal headache"),
    ("Headache on one side", "unilateral headache"), ("Throbbing headache", "pulsating headache"),
    ("Sensitivity to light", "photophobia"), ("Blurry vision", "visual changes"), ("Seeing double", "diplopia"),
    ("Dizzy spells", "dizziness"), ("Vertigo", "dizziness"), ("Loss of balance", "ataxia"), ("Muscle twitching", "fasciculations"),
    ("Shaky hands", "tremor"), ("My hands are shaking", "tremor"), ("My handwriting got smaller", "micrographia"),
    ("I passed out in the kitchen", "syncope"), ("Confused last night", "altered mental status"),
    ("My tongue is swollen", "angioedema"), ("Swelling of the lips", "angioedema"), ("I can't breathe", "dyspnea"),
    ("Arm weakness", "hemiparesis"), ("Weakness in my left arm", "hemiparesis"), ("Numb feet", "numbness"), ("Weakness in my legs", "muscle weakness"),
    ("Trouble focusing", "poor concentration"), ("Feeling down", "depressed mood"), ("Lost interest in things", "anhedonia"),
    ("I want to die", "suicidal ideation"), ("Nervousness", "anxiety"),
    ("Stomach ache", "abdominal pain"), ("Pain in the upper right belly", "right upper quadrant pain"),
    ("Pain in my lower left belly", "left lower quadrant pain"), ("Upper belly pain", "epigastric pain"),
    ("Upper belly pain", "abdominal pain"), ("Nauseous", "nausea"), ("Throwing up", "vomiting"),
    ("Loose stools", "diarrhea"), ("Constipated", "constipation"), ("Bloated", "bloating"),
    ("Food gets stuck", "dysphagia"), ("Blood in my poop", "rectal bleeding"), ("Yellow eyes", "jaundice"),
    ("Change in bowel habits", "altered bowel habits"), ("Greasy stools", "steatorrhea"),
    ("Frequent urination", "polyuria"), ("Peeing at night", "nocturia"), ("Always thirsty", "polydipsia"),
    ("Weak urine stream", "urinary obstruction"), ("Pink urine", "hematuria"), ("Lost weight", "weight loss"),
    ("Sweating at night", "night sweats"), ("Swollen knuckles", "joint swelling"), ("Stiff in the morning", "morning stiffness"),
    ("Backache", "back pain"), ("Pain all over", "widespread pain"), ("Pain in both shoulders", "shoulder girdle pain"),
    ("Swollen big toe", "podagra"), ("Fingers turn white in the cold", "Raynaud phenomenon"), ("Pale skin", "pallor"),
    ("Sores in my mouth", "oral ulcers"), ("Bulging eyes", "exophthalmos"), ("Lump in my neck", "cervical lymphadenopathy"),
])
def test_everyday_words_count_as_the_finding(entry, finding):
    assert AIMatcher().said({"text": entry}, finding), (entry, finding)


@pytest.mark.parametrize("entry, finding", [
    ("Restless legs", "restlessness"), ("Night sweats", "diaphoresis"), ("Sensitivity to sunlight", "photophobia"),
    ("Weak urine stream", "weakness"), ("Pale stools", "pallor"), ("Bruise on my arm after a fall", "easy bruising"),
    ("Pain in the side of my head", "flank pain"), ("Eyelid twitching", "fasciculations"), ("No stomach pain", "abdominal pain"),
    ("Not dizzy", "dizziness"), ("Sore throat", "dysphagia"), ("Hot flashes", "flushing"), ("Swollen ankles", "joint swelling"),
    ("Tremor", "resting tremor"), ("Cough", "productive cough"), ("Headache", "temporal headache"),
    ("The bank pays no interest", "anhedonia"), ("Shaking hands with everyone at church", "tremor"),
    ("Small handwriting on the bottle, can't read it", "micrographia"),
    ("I was confused about which pill to take", "altered mental status"),
])
def test_everyday_words_that_mean_something_else_dont_count(entry, finding):
    assert not AIMatcher().said({"text": entry}, finding), (entry, finding)


def test_no_word_stands_for_two_findings():
    from src.analysis.ai_matcher import CLINICAL_SYNONYMS

    owner = {}
    for finding, words in CLINICAL_SYNONYMS.items():
        for word in (finding, *words):
            assert owner.setdefault(word, finding) == finding, (word, owner[word], finding)


@pytest.mark.parametrize("entries, cond_id", [
    (("Chest pressure", "Pain in my left arm", "Sweating"), "coronary_artery_disease"),
    (("Swollen leg", "Pain in the calf", "D-dimer"), "deep_vein_thrombosis"),
    (("Headache at the temples", "Jaw pain when chewing", "Tender scalp"), "giant_cell_arteritis"),
    (("Fast heartbeat", "Coughing up blood", "Chest pain when breathing in"), "pulmonary_embolism"),
])
def test_an_emergency_is_noticed_in_everyday_words(entries, cond_id):
    timeline = {"symptoms": [symptom(name) for name in entries if name != "D-dimer"],
                "labs": [{"name": "D-dimer", "value": 1900, "flag": "High", "test_date": "2026-12-01"}] if "D-dimer" in entries else []}
    condition = ranked(**timeline)[cond_id]
    assert condition["worth_asking"] and "911" in condition["right_away"]


def test_everyday_complaints_in_everyday_words_name_no_condition():
    tired = ("Tired all the time", "Stomach ache", "Loss of balance", "Blurry vision", "Fast heartbeat", "Sweating",
             "Frequent urination", "Backache", "Dizzy spells", "Can't sleep", "Nauseous", "Loose stools", "Trouble focusing")
    assert [cond_id for cond_id, condition in ranked(symptoms=[symptom(name) for name in tired]).items()
            if condition["worth_asking"]] == []
