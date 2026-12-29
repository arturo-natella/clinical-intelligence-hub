"""Each part of each pattern rule, found the way a record states it.

STATED lists, for every part of every rule, how a record would say it. NOT_STATED lists what
looks alike and must not count: another test with a similar name, a normal statement, the
same word with another meaning. Every record here is invented.
"""

import pytest

from src.analysis.diagnostic_engine.cross_specialty import SYSTEMIC_DISEASE_TRIADS
from src.analysis.diagnostic_engine.evidence_match import build_evidence


def lab(name, value=None, flag=None, day="2026-10-01", **more) -> dict:
    return {"name": name, "value": value, "flag": flag, "test_date": day, **more}


def positive(name) -> dict:
    return lab(name, value_text="Positive")


def negative(name) -> dict:
    return lab(name, value_text="Negative")


def taking(*names, status="active") -> dict:
    return {"clinical_timeline": {"medications": [{"name": name, "status": status} for name in names]}}


def diagnosed(*names) -> dict:
    return {"clinical_timeline": {"diagnoses": [{"name": name, "status": "Active"} for name in names]}}


def gene(name, variant, significance) -> dict:
    return {"clinical_timeline": {"genetics": [
        {"gene": name, "variant": variant, "clinical_significance": significance},
    ]}}


NOTHING = {"clinical_timeline": {}}  # for a part that says a test was never done
WOMAN_OF_28 = {"demographics": {"biological_sex": "female", "age": 28}}


def stating(example) -> dict:
    """A record that states one thing: a diagnosis by its name, a lab result, or a whole profile."""
    if isinstance(example, str):
        return diagnosed(example)
    return {"clinical_timeline": {"labs": [example]}} if "name" in example else example


def found(condition, part, example) -> str:
    _, find = SYSTEMIC_DISEASE_TRIADS[condition]["findings"][part]
    return find(build_evidence(stating(example)))


STATED = {
    "Sarcoidosis": {
        "nodes": ["Bilateral hilar lymphadenopathy", "Mediastinal and bilateral hilar adenopathy",
                  "Enlarged hilar lymph nodes on both sides", "Bilateral hilar lymph node enlargement"],
        "granulomas": ["Non-caseating granulomas on biopsy", "Granulomatous inflammation"],
        "uveitis": ["Anterior uveitis"],
        "nodosum": ["Erythema nodosum"],
        "calcium": [lab("Calcium, Total", 11.2, "High"), lab("Calcium, Ionized", 1.42, "High"), "Hypercalcemia"],
        "ACE": [lab("Angiotensin Converting Enzyme (ACE)", 95, "High"), lab("ACE level", 95, "High")],
    },
    "Lupus (SLE)": {
        "ANA": [positive("ANA Screen, IFA"), positive("Antinuclear Antibodies (ANA)"),
                lab("ANA Titer", value_text="1:320", flag="High"), positive("ANA w/Reflex"), positive("ANA Direct"),
                positive("Antinuclear Antibody, HEp-2 Substrate")],
        "rash": ["Malar rash", "Butterfly rash across the cheeks"],
        "mouth_ulcers": ["Oral ulcers", "Recurrent mouth ulcers"],
        "swollen_joints": ["Synovitis of both wrists", "Swollen joints in both hands", "Joint swelling"],
        "fluid": ["Pericarditis", "Small left pleural effusion", "Pericardial effusion", "Serositis"],
        "urine_protein": ["Proteinuria"],
        "low_complement": [lab("Complement C3", 50, "Low"), lab("C4", 8, "Low"),
                           lab("Complement, Total (CH50)", 12, "Low")],
        "dsDNA_or_Smith": [positive("Anti-dsDNA antibody"), lab("Double-stranded DNA antibody, IgG", 85, "High"),
                           positive("Anti-Smith antibody")],
        "antiphospholipid": [lab("Anticardiolipin IgG", 62, "High"), positive("Lupus Anticoagulant"),
                             lab("Beta-2 Glycoprotein 1 IgG", 55, "High")],
    },
    "Hemochromatosis": {
        "saturation": [lab("Transferrin Saturation", 62, "High"), lab("Iron Saturation", 62, "High"),
                       lab("% Saturation", 62, "High")],
        "ferritin": [lab("Ferritin", 480, "High"), lab("Ferritin, Serum", 480, "High")],
        "no_saturation_test": [NOTHING],
        "liver": ["Cirrhosis", "Chronic liver disease", "Hepatomegaly"],
        "bronze_skin": ["Bronze skin"],
        "joints": ["Joint pain"],
    },
    "Ehlers-Danlos Syndrome (EDS)": {
        "flexible": ["Joint hypermobility", "Hypermobile joints", "Generalized hypermobility"],
        "stretchy_skin": ["Skin hyperextensibility", "Hyperextensible skin"],
        "dislocations": ["Recurrent shoulder dislocations", "Patellar subluxation"],
        "bruising": ["Easy bruising"],
        "pain": ["Chronic pain"],
    },
    "Multiple Sclerosis (MS)": {
        "optic_neuritis": ["Optic neuritis"],
        "scan": ["Periventricular demyelinating lesions", "Findings consistent with demyelination"],
        "spinal_fluid": [positive("Oligoclonal bands, CSF"), positive("Oligoclonal Banding, CSF"),
                         "Oligoclonal bands in the spinal fluid"],
        "feeling": ["Tingling in both hands", "Numbness of the left leg", "Paresthesia", "Pins and needles in the feet"],
        "weakness": ["Muscle weakness"],
    },
    "Sjögren's Syndrome": {
        "SSA_negative": [negative("SSA (Ro) antibody")],
        "SSA_unread": [lab("SSA (Ro) antibody", 12)],
        "dry_eyes": ["Dry eyes", "Dry eye syndrome"],
        "dry_mouth": ["Dry mouth", "Xerostomia"],
        "SSA": [positive("SSA (Ro) antibody"), positive("Anti-SSA"), lab("SS-A/Ro Antibody, IgG", 6.2, "High")],
        "eye_damage": ["Keratoconjunctivitis sicca"],
        "glands": ["Parotid swelling", "Swollen salivary glands", "Parotid gland enlargement",
                   "Salivary gland swelling"],
    },
    "Celiac Disease": {
        "antibodies": [lab("Tissue Transglutaminase IgA", 85, "High"), positive("tTG-IgA"),
                       positive("Endomysial Antibody IgA")],
        "skin": ["Dermatitis herpetiformis"],
        "diarrhea": ["Chronic diarrhea", "Diarrhea"],
        "fatty_stools": ["Steatorrhea"],
        "weight_loss": ["Weight loss", "Unintentional weight loss"],
        "iron": ["Iron deficiency anemia", "Iron deficiency"],
        "bloating": ["Bloating"],
        "test_negative": [lab("Tissue Transglutaminase IgA", 2, "Normal"), negative("tTG-IgA")],
        "test_unread": [lab("tTG-IgA", 85)],
    },
    "Mast Cell Activation Syndrome (MCAS)": {
        "skin": ["Flushing", "Hives", "Chronic urticaria", "Angioedema"],
        "gut": ["Diarrhea", "Abdominal cramps"],
        "circulation": ["Hypotension", "Fainting", "Syncope"],
        "airways": ["Wheezing"],
        "mediator": [lab("Tryptase", 22, "High"), lab("Histamine, Plasma", 12, "High"),
                     lab("N-Methylhistamine, Urine", 310, "High"),
                     lab("Prostaglandin D2, 24 Hour Urine", 480, "High"),
                     lab("2,3-Dinor-11 Beta-Prostaglandin F2 Alpha, Urine", 6200, "High")],
    },
    "POTS (Postural Orthostatic Tachycardia Syndrome)": {
        "dizzy_standing": ["Dizziness on standing", "Lightheadedness on standing", "Orthostatic intolerance"],
        "racing_standing": ["Postural tachycardia", "Racing heart on standing", "Palpitations on standing"],
    },
    "Wilson's Disease": {
        "eye_rings": ["Kayser-Fleischer rings"],
        "ceruloplasmin": [lab("Ceruloplasmin", 9, "Low")],
        "urine_copper": [lab("Copper, 24 Hour Urine", 180, "High"), lab("Urine Copper", 180, "High")],
        "liver": ["Cirrhosis", "Chronic liver disease", "Autoimmune hepatitis"],
        "movement": ["Tremor", "Dysarthria", "Parkinsonism"],
        "mood": ["Depression", "Personality change"],
    },
    "Addison's Disease": {
        "cortisol_not_low": [lab("Cortisol, AM", 30, "High")],
        "cortisol_unread": [lab("Cortisol", 15)],
        "cortisol": [lab("Cortisol, AM", 2.1, "Low"), lab("Cortisol", 2.1, "Low"), lab("Cortisol, 8 AM", 2.1, "Low")],
        "ACTH": [lab("ACTH", 210, "High"), lab("Adrenocorticotropic Hormone (ACTH)", 210, "High")],
        "dark_skin": ["Hyperpigmentation"],
        "salt": ["Salt craving"],
        "sodium": [lab("Sodium", 128, "Low"), "Hyponatremia"],
        "potassium": [lab("Potassium", 5.9, "High"), "Hyperkalemia"],
        "low_pressure": ["Hypotension", "Low blood pressure"],
        "weight_loss": ["Weight loss"],
    },
    "Cushing's Syndrome": {
        "urine": [lab("Cortisol, Free, 24 Hour Urine", 310, "High"), lab("Urinary Free Cortisol", 310, "High")],
        "saliva": [lab("Late-night salivary cortisol", 0.4, "High"), lab("Cortisol, Saliva", 0.4, "High")],
        "dexamethasone": [lab("Cortisol after 1 mg dexamethasone", 6.2, "High"),
                          lab("Dexamethasone Suppression Test", 6.2, "High")],
        "bruising": ["Easy bruising"],
        "red_face": ["Facial plethora", "Moon face"],
        "thighs": ["Proximal muscle weakness", "Proximal myopathy"],
        "purple_marks": ["Purple striae", "Wide violaceous striae on the abdomen"],
    },
    "Fibromyalgia": {
        "pain": ["Widespread pain", "Chronic widespread pain", "Pain all over"],
        "tired": ["Fatigue", "Feeling tired all the time", "Exhaustion"],
        "sleep": ["Unrefreshing sleep", "Waking unrefreshed", "Sleep disturbance"],
        "thinking": ["Brain fog", "Cognitive dysfunction", "Cognitive impairment", "Trouble concentrating"],
    },
    "Chronic Fatigue Syndrome (ME/CFS)": {
        "tired": ["Fatigue"],
        "after_effort": ["Post-exertional malaise"],
        "sleep": ["Unrefreshing sleep", "Waking unrefreshed"],
        "thinking": ["Brain fog"],
        "upright": ["Orthostatic intolerance"],
    },
    "Antiphospholipid Syndrome (APS)": {
        "antibody": [positive("Lupus Anticoagulant"), lab("Anticardiolipin IgM", 48, "High"),
                     lab("Beta-2 Glycoprotein I Antibodies", 60, "High")],
        "clot": ["Deep vein thrombosis", "Deep venous thrombosis of the left leg", "History of DVT",
                 "Pulmonary embolism", "Bilateral pulmonary emboli", "Venous thromboembolism"],
        "stroke": ["Ischemic stroke", "Stroke", "Cerebrovascular accident"],
        "pregnancy_losses": ["Recurrent pregnancy loss", "Recurrent miscarriages", "Multiple miscarriages"],
        "platelets": [lab("Platelet Count", 92, "Low"), lab("Platelets", 92, "Low"), "Thrombocytopenia"],
    },
    "Behçet's Disease": {
        "eyes": ["Uveitis"],
        "mouth": ["Recurrent oral ulcers", "Mouth ulcers"],
        "genital": ["Genital ulcers"],
        "skin": ["Erythema nodosum"],
        "vessels": ["Vasculitis"],
        "pathergy": ["Positive pathergy test", "Pathergy test: positive"],
    },
    "Amyloidosis": {
        "light_chains": [lab("Kappa Free Light Chains", 190, "High"), lab("Free Lambda Light Chains", 210, "High"),
                         "Monoclonal gammopathy of undetermined significance (MGUS)",
                         "Monoclonal protein on serum electrophoresis"],
        "heart": ["Cardiomyopathy", "Restrictive cardiomyopathy", "Heart failure with preserved ejection fraction"],
        "kidney": ["Nephrotic syndrome", "Nephrotic-range proteinuria"],
        "nerves": ["Peripheral neuropathy"],
        "liver": ["Hepatomegaly"],
        "tongue": ["Macroglossia"],
        "eye_bruises": ["Periorbital purpura", "Bruising around the eyes"],
        "carpal": ["Bilateral carpal tunnel syndrome"],
    },
    "Thyroid Eye Disease (Graves')": {
        "bulging": ["Exophthalmos", "Proptosis of both eyes", "Bulging eyes"],
        "double_vision": ["Double vision", "Diplopia"],
        "overactive": [lab("TSH", 0.01, "Low"), lab("TSH w/ reflex to FT4", 0.01, "Low"), "Graves' disease",
                       "Hyperthyroidism"],
        "antibodies": [lab("TSH Receptor Antibody (TRAb)", 8.2, "High"),
                       lab("Thyroid Stimulating Immunoglobulin", 310, "High")],
    },
    "Inflammatory Bowel Disease (IBD)": {
        "bloody": ["Bloody diarrhea"],
        "fistula": ["Perianal fistula"],
        "calprotectin": [lab("Calprotectin, Fecal", 480, "High"), lab("Fecal Calprotectin", 480, "High")],
        "diarrhea": ["Diarrhea"],
        "belly": ["Abdominal pain"],
        "weight_loss": ["Weight loss"],
    },
    "Systemic Vasculitis": {
        "ANCA": [positive("ANCA Screen"), positive("ANCA, IFA"), positive("p-ANCA"),
                 lab("Myeloperoxidase (MPO) Antibody", 48, "High"), lab("Proteinase 3 Antibody", 60, "High")],
        "purpura": ["Palpable purpura"],
        "kidney": ["Glomerulonephritis"],
        "lungs": ["Hemoptysis", "Coughing up blood"],
        "skin": ["Skin ulcers on the lower legs"],
        "nerves": ["Mononeuritis multiplex"],
    },
    "Hyperparathyroidism": {
        "calcium": [lab("Calcium", 11.4, "High"), "Hypercalcemia"],
        "PTH": [lab("PTH, Intact", 120, "High"), lab("Parathyroid Hormone", 120, "High")],
        "PTH_unread": [lab("PTH, Intact", 40)],
        "no_PTH_test": [NOTHING],
        "stones": ["Kidney stones", "Nephrolithiasis", "Renal calculi"],
        "bones": ["Osteoporosis"],
    },
    "Systemic Sclerosis (Scleroderma)": {
        "thick_skin": ["Skin thickening of the fingers", "Thickened skin of the fingers of both hands"],
        "raynaud": ["Raynaud's phenomenon", "Raynaud phenomenon"],
        "fingers": ["Sclerodactyly"],
        "sores": ["Digital ulcers"],
        "antibodies": [positive("Anti-centromere antibody"), positive("Scl-70 Antibody"),
                       positive("Anti-topoisomerase I antibody")],
        "lungs": ["Interstitial lung disease", "Pulmonary fibrosis"],
        "lung_arteries": ["Pulmonary arterial hypertension"],
    },
    "Vitamin B12 Deficiency": {
        "low_B12": [lab("Vitamin B12", 140, "Low"), lab("B12", 140, "Low"), lab("Cobalamin (Vitamin B12)", 140, "Low"),
                    lab("Vitamin B-12", 140, "Low")],
        "MMA": [lab("Methylmalonic Acid", 480, "High"), lab("MMA", 480, "High")],
        "feeling": ["Numbness in both feet", "Tingling in feet"],
        "tongue": ["Glossitis"],
        "balance": ["Balance problems", "Gait ataxia"],
        "memory": ["Memory loss"],
        "tired": ["Fatigue"],
        "anemia": ["Anemia", lab("Hemoglobin", 10.1, "Low"), lab("Hgb", 10.1, "Low")],
        "big_cells": [lab("MCV", 104, "High"), lab("Mean Corpuscular Volume (MCV)", 104, "High")],
        "risk": [taking("Metformin 1000 mg"), taking("Omeprazole"), taking("Ranitidine 150 mg"),
                 taking("Dexlansoprazole"), "Celiac disease", "Coeliac disease", "Gastric bypass",
                 "Atrophic gastritis", "History of sleeve gastrectomy", "History of bariatric surgery"],
        "test_not_low": [lab("Vitamin B12", 1500, "High")],
        "test_unread": [lab("Vitamin B12", 350)],
    },
    "Iron Deficiency": {
        "ferritin": [lab("Ferritin", 6, "Low")],
        "saturation": [lab("Transferrin Saturation", 8, "Low"), lab("Iron Saturation", 8, "Low")],
        "diagnosed": ["Iron deficiency anemia", "Iron deficiency"],
        "anemia": ["Anemia", lab("Hemoglobin", 10.1, "Low")],
        "small_cells": [lab("MCV", 72, "Low"), "Microcytic anemia"],
        "no_ferritin_test": [NOTHING],
    },
    "Vitamin D Deficiency": {
        "low": [lab("Vitamin D, 25-Hydroxy", 14, "Low"), lab("25-OH Vitamin D", 14, "Low"), lab("Vitamin D", 14, "Low"),
                lab("25-Hydroxyvitamin D", 14, "Low"), lab("Vitamin D, 25-OH, Total", 14, "Low")],
    },
    "Obstructive Sleep Apnea": {
        "sleepy": ["Excessive daytime sleepiness", "Daytime sleepiness"],
        "snoring": ["Loud snoring"],
        "pauses": ["Witnessed apneas", "Gasping at night", "Stops breathing during sleep",
                   "Pauses in breathing at night"],
        "pressure": ["Hypertension", "Essential hypertension", "High blood pressure"],
    },
    "Paraneoplastic Syndrome": {
        "antibody": [positive("Anti-Hu antibody"), positive("Anti-Yo (PCA-1) antibody"),
                     positive("Amphiphysin Antibody")],
        "fast_ataxia": ["Rapidly progressive cerebellar ataxia", "Subacute cerebellar degeneration"],
        "lambert_eaton": ["Lambert-Eaton myasthenic syndrome"],
    },
    "Marfan Syndrome": {
        "lens": ["Ectopia lentis", "Lens subluxation", "Dislocated lens"],
        "aorta": ["Aortic root dilation", "Aortic root dilatation", "Aortic root aneurysm", "Dilated aortic root",
                  "Aortic root enlargement"],
        "gene": [gene("FBN1", "c.1585C>T", "Pathogenic")],
        "wrist_thumb": ["Arachnodactyly"],
        "chest": ["Pectus excavatum"],
        "spine": ["Scoliosis"],
        "lung": ["Spontaneous pneumothorax"],
        "dura": ["Dural ectasia"],
        "valve": ["Mitral valve prolapse"],
    },
    "Lead Toxicity": {
        "blood_lead": [lab("Lead, Blood", 28, "High"), lab("Lead", 28, "High"), lab("Blood Lead Level", 28, "High"),
                       lab("Lead, Venous", 28, "High")],
    },
    "Lyme Disease": {
        "rash": ["Erythema migrans", "Bull's-eye rash"],
        "test": [positive("Lyme Disease Antibody"), positive("Lyme IgG Western Blot"),
                 positive("Borrelia burgdorferi Antibodies"), positive("Lyme Disease Ab w/Reflex to Blot")],
        "face": ["Facial palsy", "Bell's palsy"],
        "meningitis": ["Meningitis"],
        "heart": ["Heart block"],
        "knee": ["Swollen knee", "Knee effusion"],
        "nerve_root": ["Radiculopathy"],
    },
    "Hypothyroidism": {
        "TSH": [lab("TSH", 8.4, "High"), lab("Thyroid Stimulating Hormone", 8.4, "High"),
                lab("TSH, 3rd Generation", 8.4, "High"), lab("TSH w/ reflex to FT4", 8.4, "High")],
    },
    "Pheochromocytoma": {
        "metanephrines": [lab("Metanephrines, Plasma Free", 210, "High"), lab("Normetanephrine, Free", 480, "High"),
                          lab("Metanephrines, Fractionated, 24 Hour Urine", 900, "High")],
    },
    "Dermatomyositis": {
        "eyelid_rash": ["Heliotrope rash"],
        "knuckle_bumps": ["Gottron's papules", "Gottron papules"],
        "weakness": ["Proximal muscle weakness"],
        "CK": [lab("Creatine Kinase (CK)", 2400, "High"), lab("CK", 2400, "High"), lab("CPK", 2400, "High"),
               lab("Aldolase", 18, "High")],
        "antibody": [positive("Anti-Jo-1 antibody"), positive("Mi-2 Antibody"), positive("Anti-MDA5 antibody")],
        "swallowing": ["Dysphagia", "Trouble swallowing", "Difficulty swallowing"],
        "lungs": ["Interstitial lung disease"],
    },
    "Granulomatosis with Polyangiitis (Wegener's)": {
        "cANCA": [positive("c-ANCA"), lab("PR3 Antibody", 60, "High"), lab("Proteinase 3 Antibody", 60, "High")],
        "nose": ["Nasal crusting", "Bloody nasal discharge"],
        "cartilage": ["Saddle nose deformity"],
        "hearing": ["Hearing loss"],
        "sinuses": ["Chronic sinusitis"],
        "kidney": ["Glomerulonephritis"],
        "granulomas": ["Necrotizing granulomas"],
        "lung_nodules": ["Pulmonary nodules", "Lung nodule", "Cavitation"],
    },
    "Complex Regional Pain Syndrome (CRPS)": {
        "pain": ["Burning pain in the left hand"],
        "sensitive": ["Allodynia", "Hyperesthesia"],
        "color_or_temperature": ["Skin color changes", "Temperature asymmetry"],
        "swelling_or_sweat": ["Swelling of the left hand", "Excessive sweating"],
        "movement_hair_nails": ["Muscle weakness", "Tremor", "Hair changes", "Nail changes"],
    },
    "Medicine review": {
        "five_or_more_medicines": [taking("Metformin", "Lisinopril", "Atorvastatin", "Omeprazole", "Aspirin")],
    },
    "Malabsorption Syndrome": {
        "fatty_stools": ["Steatorrhea"],
        "diarrhea": ["Chronic diarrhea"],
        "low_nutrient": [lab("Ferritin", 6, "Low"), lab("Vitamin B12", 140, "Low"), lab("Folate", 2.1, "Low"),
                         lab("Vitamin D, 25-Hydroxy", 14, "Low"), lab("Albumin", 2.9, "Low"),
                         lab("Magnesium", 1.2, "Low"), "Iron deficiency"],
        "weight_loss": ["Weight loss"],
    },
    "Polycystic Ovary Syndrome (PCOS)": {
        "woman_under_50": [WOMAN_OF_28],
        "periods": ["Irregular periods", "Oligomenorrhea", "Amenorrhea", "Irregular menses",
                    "Irregular menstrual cycles"],
        "male_hormones": ["Hirsutism", "Acne", lab("Testosterone, Total", 95, "High"),
                          lab("Free Testosterone", 9, "High")],
        "ovaries": ["Polycystic ovaries on ultrasound", "Polycystic-appearing ovaries",
                    "Polycystic ovarian morphology", lab("Anti-Müllerian Hormone (AMH)", 9.8, "High"),
                    lab("AMH", 9.8, "High")],
    },
    "Hereditary Hemorrhagic Telangiectasia (HHT)": {
        "nosebleeds": ["Recurrent nosebleeds", "Epistaxis"],
        "red_spots": ["Telangiectasias on the lips"],
        "avm": ["Pulmonary arteriovenous malformation", "Pulmonary AVMs", "Liver AVM", "AVM of the liver"],
        "family": ["Family history of HHT", "Mother has hereditary hemorrhagic telangiectasia"],
    },
}

# What looks alike and is something else.
NOT_STATED = {
    "Sarcoidosis": {
        # A place is not a finding, and one side is not both.
        "nodes": ["Hilar lymph nodes are normal in size", "Bilateral hilar structures are unremarkable",
                  "Right hilar lymphadenopathy", "No hilar lymphadenopathy", "Hilar lymphadenopathy is not seen"],
        "granulomas": ["Calcified granuloma in the right upper lobe", "Granuloma annulare",
                       "Pyogenic granuloma of the finger"],
        "calcium": [lab("Calcium, 24 Hour Urine", 320, "High"), lab("Calcium", 9.4, "Normal"), "Hypocalcemia",
                    taking("Calcium carbonate 500 mg")],
        "ACE": [taking("Lisinopril (ACE inhibitor)")],
    },
    "Lupus (SLE)": {
        "ANA": [negative("ANA Screen, IFA"), positive("Lupus Anticoagulant"),
                lab("ANA Titer", value_text="1:80")],  # a titer the lab did not mark
        "dsDNA_or_Smith": [positive("Anti-Sm/RNP antibody"), positive("Smooth muscle antibody")],
        "low_complement": [lab("Complement C3", 180, "High"), lab("C3a", 40, "Low"), lab("Complement C2", 1, "Low")],
        "fluid": ["No pleural effusion or pneumothorax"],
    },
    "Hemochromatosis": {
        "saturation": [lab("Oxygen Saturation", 99, "High"), lab("Transferrin", 380, "High")],
        "ferritin": [lab("Ferritin", 6, "Low"), lab("Iron", 210, "High")],
        "no_saturation_test": [lab("Transferrin Saturation", 30, "Normal")],
    },
    "Multiple Sclerosis (MS)": {
        "scan": ["Chronic inflammatory demyelinating polyneuropathy", "No demyelinating lesions",
                 "Demyelinating disease is unlikely", "Periventricular lesions",
                 # Common past 60, and a sign of small blood vessels, not of this illness.
                 "Scattered periventricular white matter lesions, likely chronic small vessel ischemic changes"],
        "optic_neuritis": ["Optic neuritis ruled out", "Rule out optic neuritis"],
        "spinal_fluid": [negative("Oligoclonal bands, CSF")],
    },
    "Sjögren's Syndrome": {
        "SSA": [positive("SSB (La) antibody"), negative("SSA (Ro) antibody")],
        "eye_damage": ["Epidemic keratoconjunctivitis"],
    },
    "Celiac Disease": {
        "antibodies": [positive("Deamidated Gliadin IgA"), lab("Immunoglobulin A (IgA)", 20, "Low")],
        "weight_loss": ["Intentional weight loss", "Weight loss surgery in 2019", "Weight loss counseling"],
        "test_negative": [positive("tTG-IgA")],
    },
    "Mast Cell Activation Syndrome (MCAS)": {
        "mediator": [lab("Tryptase", 4, "Normal"), taking("Antihistamine")],
    },
    "Wilson's Disease": {
        "eye_rings": ["Kayser-Fleischer rings absent", "No Kayser-Fleischer rings"],
        "urine_copper": [lab("Copper, Serum", 180, "High")],
        "liver": [diagnosed("Cirrhosis", "Chronic hepatitis C"), "Non-alcoholic fatty liver disease",
                  "Alcohol-related liver disease", "Metabolic dysfunction-associated steatotic liver disease"],
    },
    "Addison's Disease": {
        # A cortisol that stays low after dexamethasone is the healthy answer to that test.
        "cortisol": [lab("Cortisol after 1 mg dexamethasone", 0.9, "Low"), lab("Cortisol, Free, 24 Hour Urine", 8, "Low"),
                     lab("Cortisol, PM", 2.1, "Low")],  # in the evening a low cortisol is the healthy one
        "dark_skin": ["Post-inflammatory hyperpigmentation"],
        "sodium": [lab("Sodium, Urine", 12, "Low")],
        "potassium": [taking("Potassium chloride 20 mEq")],
    },
    "Cushing's Syndrome": {
        "urine": [lab("Cortisol, AM", 28, "High")],
        "purple_marks": ["Striae gravidarum", "Abdominal striae"],
    },
    "Antiphospholipid Syndrome (APS)": {
        "clot": ["DVT prophylaxis"],
        "stroke": ["Stroke volume index 38 mL/m2", "Heat stroke"],
        "pregnancy_losses": ["Miscarriage"],
        "platelets": [lab("Mean Platelet Volume", 7, "Low")],
    },
    "Behçet's Disease": {
        "pathergy": ["Pathergy test negative", "Pathergy test ordered"],
    },
    "Amyloidosis": {
        "light_chains": [lab("Kappa Free Light Chains", 12, "Normal")],
        "heart": ["Ischemic cardiomyopathy", "Dilated cardiomyopathy", "Stress-induced cardiomyopathy"],
        "nerves": ["Diabetic peripheral neuropathy", diagnosed("Type 2 diabetes mellitus", "Peripheral neuropathy")],
    },
    "Thyroid Eye Disease (Graves')": {
        "overactive": [lab("Free T4", 0.4, "Low"), lab("TSH Receptor Antibody (TRAb)", 0.5, "Low"), "Hypothyroidism"],
    },
    "Systemic Vasculitis": {
        "ANCA": [negative("ANCA Screen"), positive("Atypical p-ANCA")],
        "purpura": ["Senile purpura", "Immune thrombocytopenic purpura"],
    },
    "Hyperparathyroidism": {
        "PTH": [lab("PTH-related peptide", 4.2, "High"), lab("PTH, Intact", 4, "Low")],
        "no_PTH_test": [lab("PTH, Intact", 4, "Low")],
    },
    "Systemic Sclerosis (Scleroderma)": {
        # The rule is about the fingers; a mammogram report uses the same two words.
        "thick_skin": ["Skin thickening of the left breast", "Skin thickening"],
    },
    "Vitamin B12 Deficiency": {
        "low_B12": [lab("Folate", 3, "Low")],
        "anemia": [lab("Hemoglobin A1c", 5.2, "Low"), lab("Mean Corpuscular Hemoglobin", 24, "Low")],
        "big_cells": [lab("MCH", 34, "High"), lab("MCHC", 37, "High")],
        "risk": [taking("Metformin", status="discontinued"), taking("Lisinopril")],
    },
    "Iron Deficiency": {
        "saturation": [lab("Oxygen Saturation", 88, "Low"), lab("Transferrin", 150, "Low")],
        "ferritin": [lab("Iron", 30, "Low")],
        "no_ferritin_test": [lab("Ferritin", 60, "Normal")],
    },
    "Vitamin D Deficiency": {
        # The active form and the D2 part alone are other tests.
        "low": [lab("Vitamin D, 1,25-Dihydroxy", 15, "Low"), lab("Vitamin D, 25-OH, D2", 2, "Low"),
                taking("Vitamin D3 2000 IU")],
    },
    "Obstructive Sleep Apnea": {
        "pressure": ["Pulmonary hypertension", "Portal hypertension", "Ocular hypertension"],
        "snoring": ["No snoring"],
    },
    "Marfan Syndrome": {
        "gene": [gene("FBN1", "c.1875T>C", "Benign")],
        "aorta": ["Aortic root is normal in size"],
    },
    "Lead Toxicity": {
        "blood_lead": [lab("Lead, Urine", 28, "High"), lab("Lead", 2, "Normal")],
    },
    "Hypothyroidism": {
        "TSH": [lab("TSH", 2.1, "Normal"), lab("TSH", 0.01, "Low"), lab("TSH Receptor Antibody", 8, "High"),
                taking("Levothyroxine 75 mcg")],
    },
    "Dermatomyositis": {
        "CK": [lab("CK-MB", 12, "High")],
    },
    "Granulomatosis with Polyangiitis (Wegener's)": {
        "cANCA": [positive("p-ANCA"), lab("MPO Antibody", 48, "High")],
        "granulomas": ["Calcified granuloma in the right upper lobe"],
        "lung_nodules": ["No pulmonary nodules"],
    },
    "Medicine review": {
        "five_or_more_medicines": [taking("Metformin", "Lisinopril", "Atorvastatin", "Omeprazole")],
    },
    "Malabsorption Syndrome": {
        "diarrhea": ["Diarrhea"],  # the rule asks for long-lasting diarrhea
    },
    "Polycystic Ovary Syndrome (PCOS)": {
        "woman_under_50": [{"demographics": {"biological_sex": "female", "age": 62}},
                           {"demographics": {"biological_sex": "male", "age": 28}}],
        "male_hormones": [lab("Testosterone, Total", 20, "Low")],
    },
    "Hereditary Hemorrhagic Telangiectasia (HHT)": {
        "family": ["Hereditary hemorrhagic telangiectasia"],
        "red_spots": ["Mother has hereditary hemorrhagic telangiectasia"],
    },
}


def each(table):
    return [
        pytest.param(condition, part, example, id=f"{condition}: {part} [{number}]")
        for condition, parts in table.items() for part, examples in parts.items()
        for number, example in enumerate(examples, 1)
    ]


@pytest.mark.parametrize("condition, part, example", each(STATED))
def test_a_part_of_a_rule_is_found_the_way_a_record_states_it(condition, part, example):
    assert found(condition, part, example)


@pytest.mark.parametrize("condition, part, example", each(NOT_STATED))
def test_what_only_looks_like_a_part_of_a_rule_is_not_counted(condition, part, example):
    assert found(condition, part, example) == ""


def test_every_part_of_every_rule_has_an_example():
    parts = {(condition, part) for condition, entry in SYSTEMIC_DISEASE_TRIADS.items() for part in entry["findings"]}

    assert {(condition, part) for condition, stated in STATED.items() for part in stated} == parts


OTHER_WAY = {"High": "Low", "Low": "High", "Normal": "High", "Positive": "Negative", "Negative": "Positive"}


def turned(result: dict) -> dict:
    """The same lab result pointing the other way."""
    other = dict(result)
    for key in ("flag", "value_text"):
        if other.get(key) in OTHER_WAY:
            other[key] = OTHER_WAY[other[key]]
    return other


@pytest.mark.parametrize("condition, part, example", [
    case for case in each(STATED) if isinstance(case.values[2], dict) and "name" in case.values[2]
    # A bare number points no way. What a rule does with one is in test_pattern_review.py.
    and (case.values[2].get("flag") or case.values[2].get("value_text"))
])
def test_a_lab_result_counts_only_in_the_direction_the_rule_names(condition, part, example):
    assert turned(example) != example
    assert found(condition, part, turned(example)) == ""


def test_a_light_chain_ratio_counts_when_it_is_out_of_range_either_way():
    for flag in ("High", "Low"):
        assert found("Amyloidosis", "light_chains", lab("Kappa/Lambda Ratio", 0.1, flag))
    assert found("Amyloidosis", "light_chains", lab("Kappa/Lambda Ratio", 1.1, "Normal")) == ""


def test_a_parathyroid_hormone_that_is_not_low_is_the_finding():
    assert found("Hyperparathyroidism", "PTH", lab("Parathyroid Hormone", 55, "Normal"))
    assert found("Hyperparathyroidism", "PTH", lab("Parathyroid Hormone", 4, "Low")) == ""


# ── Which parts decide ──────────────────────────────────────

# The single findings that are enough by themselves: a deciding test, or a sign that belongs to
# one illness. A complaint alone never is, and for the conditions not listed nothing is.
ENOUGH_ALONE = {
    "Sarcoidosis": {"nodes"},
    "Hemochromatosis": {"saturation"},
    "Multiple Sclerosis (MS)": {"optic_neuritis", "scan", "spinal_fluid"},
    "Celiac Disease": {"antibodies", "skin"},
    "Wilson's Disease": {"eye_rings"},
    "Addison's Disease": {"cortisol"},
    "Cushing's Syndrome": {"urine", "saliva", "dexamethasone"},
    "Amyloidosis": {"tongue", "eye_bruises"},
    "Inflammatory Bowel Disease (IBD)": {"bloody", "fistula"},
    "Systemic Sclerosis (Scleroderma)": {"thick_skin"},
    "Vitamin B12 Deficiency": {"low_B12", "MMA"},
    "Iron Deficiency": {"ferritin", "saturation", "diagnosed"},
    "Vitamin D Deficiency": {"low"},
    "Paraneoplastic Syndrome": {"antibody", "fast_ataxia", "lambert_eaton"},
    "Lead Toxicity": {"blood_lead"},
    "Lyme Disease": {"rash"},
    "Hypothyroidism": {"TSH"},
    "Pheochromocytoma": {"metanephrines"},
    "Medicine review": {"five_or_more_medicines"},
}


@pytest.mark.parametrize("condition", list(SYSTEMIC_DISEASE_TRIADS))
def test_one_finding_alone_is_enough_only_where_it_decides(condition):
    entry = SYSTEMIC_DISEASE_TRIADS[condition]

    assert {part for part in entry["findings"] if entry["rule"]({part})} == ENOUGH_ALONE.get(condition, set())


def decides(rule, parts, part) -> bool:
    """Whether some set of found parts gives another answer with this part than without it."""
    others = [name for name in parts if name != part]
    for number in range(2 ** len(others)):
        chosen = {name for place, name in enumerate(others) if number >> place & 1}
        if bool(rule(chosen | {part})) != bool(rule(chosen)):
            return True
    return False


# Shown with an alert when the record has them, and never the reason for one. A deciding test
# that stands in the record as a bare number changes only what the question asks.
ONLY_SHOWN = {
    "Sjögren's Syndrome": {"SSA_unread"},
    "Celiac Disease": {"test_unread"},
    "Addison's Disease": {"cortisol_unread"},
    "Vitamin B12 Deficiency": {"test_unread"},
    "Hemochromatosis": {"liver", "bronze_skin", "joints"},
    "Multiple Sclerosis (MS)": {"feeling", "weakness"},
    "Hyperparathyroidism": {"stones", "bones"},
    "Iron Deficiency": set(),
}


@pytest.mark.parametrize("condition", list(SYSTEMIC_DISEASE_TRIADS))
def test_every_part_a_rule_names_changes_its_answer(condition):
    entry = SYSTEMIC_DISEASE_TRIADS[condition]
    parts = list(entry["findings"])

    idle = {part for part in parts if not decides(entry["rule"], parts, part)}

    assert idle == ONLY_SHOWN.get(condition, set())
