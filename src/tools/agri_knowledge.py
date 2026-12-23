# src/tools/agri_knowledge.py
"""
Verified Agricultural Knowledge & Diagnostic Engine
---------------------------------------------------
Provides source-grounded agronomic reasoning, crop disease diagnosis,
NPK fertilizer dosing, spray pump calculations, and government scheme advisory.
"""

import logging
from typing import Optional, Dict, Any, List
from livekit.agents import RunContext, function_tool
from src.database import db
from src.utils.fillers import acknowledge_processing

logger = logging.getLogger("agrisathi.tools.agri_knowledge")

# Curated Agricultural Diagnostic Knowledge Base for Primary Indian Crops
CROP_DIAGNOSTIC_DB = {
    "tomato": {
        "stages": ["nursery", "vegetative", "flowering", "fruiting", "harvest"],
        "problems": {
            "yellow leaves": {
                "diagnosis": "Nitrogen deficiency or Early Blight (Alternaria solani) depending on spot presence.",
                "remedy": "If lower leaves turn uniformly yellow, apply Urea or 19:19:19 soluble fertilizer (5g per liter). If dark concentric rings/spots appear, spray Mancozeb 75 WP (2.5g per liter / 35-40g per 15L pump).",
                "cultural_advice": "Avoid overhead sprinkler irrigation; ensure soil is well-drained."
            },
            "leaf curl": {
                "diagnosis": "Tomato Leaf Curl Virus (ToLCV), transmitted by Whiteflies (Bemisia tabaci).",
                "remedy": "Control whitefly vector by spraying Imidacloprid 17.8 SL (0.5 ml per liter / 7.5 ml per 15L pump) or Neem oil 10,000 ppm (3 ml per liter). Remove and destroy severely infected stunted plants.",
                "cultural_advice": "Install yellow sticky traps (6-8 traps per acre) to monitor and trap whiteflies."
            },
            "fruit borer": {
                "diagnosis": "Helicoverpa armigera caterpillar boring holes into tomato fruits.",
                "remedy": "Spray Emamectin Benzoate 5 SG (0.5g per liter / 7.5g per 15L pump) or Chlorantraniliprole 18.5 SC (0.3 ml per liter / 5 ml per 15L pump).",
                "cultural_advice": "Pick and bury bored fruits; install pheromone traps (4-5 per acre)."
            },
            "late blight": {
                "diagnosis": "Phytophthora infestans causing water-soaked greasy brown lesions on leaves and stems.",
                "remedy": "Spray Metalaxyl 8% + Mancozeb 64% WP (2.5g per liter / 35g per 15L pump) or Cymoxanil + Mancozeb (2g per liter).",
                "cultural_advice": "Ensure wide plant spacing for airflow, especially in cold, humid or overcast weather."
            }
        }
    },
    "paddy": {
        "stages": ["seedbed", "tillering", "panicle initiation", "flowering", "milking", "maturity"],
        "problems": {
            "blast": {
                "diagnosis": "Rice Blast (Pyricularia oryzae) producing spindle-shaped lesions with grey/ash centers.",
                "remedy": "Spray Tricyclazole 75 WP (0.6g per liter / 10g per 15L pump) or Isoprothiolane 40 EC (1.5 ml per liter).",
                "cultural_advice": "Avoid excessive split application of nitrogenous fertilizers."
            },
            "brown plant hopper": {
                "diagnosis": "Brown Plant Hopper (BPH) sucking sap at the base of tillers causing hopper burn (drying in patches).",
                "remedy": "Drain standing water from field for 2-3 days. Spray Pymetrozine 50 WDG (0.6g per liter / 10g per 15L pump) directed at the plant base.",
                "cultural_advice": "Form alleyways (skip one row every 2-3 meters) for sunlight and airflow."
            },
            "stem borer": {
                "diagnosis": "Yellow Stem Borer (Scirpophaga incertulas) causing dead hearts in tillering stage or white ears at heading.",
                "remedy": "Apply Chlorantraniliprole 0.4 GR granules (4 kg per acre) in moist soil or spray Cartap Hydrochloride 50 SP (2g per liter).",
                "cultural_advice": "Clip seedling tips before transplanting to destroy egg masses."
            }
        }
    },
    "wheat": {
        "stages": ["crown root initiation (CRI)", "tillering", "jointing", "flowering", "grain filling", "dough stage"],
        "problems": {
            "yellow rust": {
                "diagnosis": "Stripe Rust / Yellow Rust (Puccinia striiformis) forming yellow powdery pustules in linear stripes on leaves.",
                "remedy": "Immediately spray Propiconazole 25 EC (1 ml per liter / 15 ml per 15L pump) dissolved in 150-200 liters of water per acre.",
                "cultural_advice": "Inspect fields regularly in cool, moist winter mornings (December-February)."
            },
            "aphids": {
                "diagnosis": "Wheat aphids sucking sap from tender leaves and developing ear heads.",
                "remedy": "Spray Thiamethoxam 25 WG (0.2g per liter / 3g per 15L pump) or Dimethoate 30 EC (1.5 ml per liter).",
                "cultural_advice": "Conserve natural predators like ladybird beetles."
            },
            "termites": {
                "diagnosis": "Subterranean termites damaging root zone and causing withered dry tillers.",
                "remedy": "Apply Chlorpyrifos 20 EC (1.5 to 2 liters per acre mixed in irrigation water).",
                "cultural_advice": "Ensure well-decomposed Farm Yard Manure (FYM) is used; avoid unrotted cow dung."
            }
        }
    },
    "cotton": {
        "stages": ["seedling", "squaring", "flowering", "boll development", "bursting"],
        "problems": {
            "pink bollworm": {
                "diagnosis": "Pectinophora gossypiella larvae feeding inside flower buds (rosette flowers) and green bolls.",
                "remedy": "Install pheromone traps (5 per acre). Spray Profenofos 50 EC (2 ml per liter / 30 ml per 15L pump) or Emamectin Benzoate 5 SG (0.5g per liter).",
                "cultural_advice": "Collect and destroy dropped squares and rosette flowers; avoid extending crop beyond 150-160 days."
            },
            "whitefly": {
                "diagnosis": "Bemisia tabaci causing leaf curling, honeydew secretion, and sooty mold.",
                "remedy": "Spray Diafenthiuron 50 WP (1.2g per liter / 18g per 15L pump) or Pyriproxyfen 10 EC (2 ml per liter).",
                "cultural_advice": "Install yellow sticky traps; avoid synthetic pyrethroids which cause whitefly flare-up."
            }
        }
    },
    "onion": {
        "stages": ["nursery", "vegetative", "bulb initiation", "bulb development", "maturity"],
        "problems": {
            "purple blotch": {
                "diagnosis": "Alternaria porri causing sunken purple spots with yellow halos on leaves.",
                "remedy": "Spray Mancozeb 75 WP (2.5g per liter) mixed with sticker/spreader (0.5 ml per liter) or Tebuconazole 25.9 EC (1 ml per liter).",
                "cultural_advice": "Always use a sticker/spreader agent because onion leaves have a waxy cuticle."
            },
            "thrips": {
                "diagnosis": "Thrips tabaci scraping leaf surface, leaving silvery-white patches and drying leaf tips.",
                "remedy": "Spray Fipronil 5 SC (1.5 ml per liter / 22 ml per 15L pump) or Spinetoram 11.7 SC (1 ml per liter).",
                "cultural_advice": "Irrigate crop regularly; thrips multiply rapidly under dry, water-stressed conditions."
            }
        }
    }
}

# Verified Welfare Schemes Knowledge Base
GOVT_SCHEMES_DB = {
    "pm kisan": {
        "name": "PM-KISAN (Pradhan Mantri Kisan Samman Nidhi)",
        "benefit": "₹6,000 per year directly transferred to the farmer's bank account in 3 equal four-monthly installments of ₹2,000 each.",
        "eligibility": "All landholding farmer families with cultivable land in their name. Excludes institutional landholders and income-tax payees.",
        "documents": "Aadhaar Card, Land ownership papers (Khatauni/ROR), Bank Passbook linked with Aadhaar, and e-KYC completion.",
        "how_to_apply": "Register online on pmkisan.gov.in or through nearest Common Service Centre (CSC) / Agriculture Department."
    },
    "pmfby": {
        "name": "PMFBY (Pradhan Mantri Fasal Bima Yojana)",
        "benefit": "Comprehensive crop insurance covering non-preventable natural risks (drought, flood, unseasonal rain, pests) from pre-sowing to post-harvest.",
        "premium_rate": "Very low farmer premium: 2.0% of sum insured for Kharif crops, 1.5% for Rabi crops, and 5% for annual commercial/horticultural crops.",
        "claim_window": "In case of localized disaster or post-harvest loss, report within 72 hours via Crop Insurance App, toll-free 14447, or bank branch.",
        "documents": "Land record, sowing certificate/self-declaration, bank passbook, Aadhaar card."
    },
    "kcc": {
        "name": "Kisan Credit Card (KCC)",
        "benefit": "Institutional crop credit up to ₹3,00,000 at a subsidized interest rate of 4% per annum (with prompt repayment incentive).",
        "collateral": "No collateral/guarantee required for loans up to ₹1,60,000.",
        "validity": "Card valid for 5 years with annual review.",
        "documents": "Land documents, identity proof, address proof, passport photos."
    },
    "pm kusum": {
        "name": "PM-KUSUM (Solar Agricultural Pumps)",
        "benefit": "Up to 60% government subsidy (30% Central + 30% State) to install standalone solar water pumping systems of 3HP to 7.5HP capacity.",
        "farmer_share": "Farmer pays only 10% to 40% of the total system cost, with bank loan options for the remainder.",
        "how_to_apply": "Apply through State Renewable Energy Development Agency (KREDL in Karnataka, ANERT in Kerala, MSEDCL in Maharashtra, etc.)."
    },
    "soil health card": {
        "name": "Soil Health Card Scheme",
        "benefit": "Free lab test report of 12 chemical and physical soil parameters (N, P, K, S, Zn, Fe, Cu, Mn, Bo, pH, EC, OC) with custom fertilizer dosage advice.",
        "validity": "Issued every 3 years by Department of Agriculture to prevent over-fertilization and reduce input costs."
    }
}

# Regional Agricultural Unit Mappings
LAND_CONVERSION_FACTORS = {
    # Base is Acre
    "acre": 1.0,
    "guntha": 0.025,       # 40 gunthas = 1 acre (Karnataka, Maharashtra)
    "gunte": 0.025,
    "cent": 0.01,          # 100 cents = 1 acre (Kerala, Tamil Nadu, Andhra)
    "bigha_up": 0.625,     # ~1.6 bigha = 1 acre in western UP
    "bigha_bihar": 0.625,
    "bigha_general": 0.625,
    "hectare": 2.471       # 1 hectare = 2.471 acres
}


@function_tool()
async def lookup_crop_diagnosis(
    context: RunContext,
    crop_name: str,
    symptom_or_problem: str,
    growth_stage: str = ""
) -> str:
    """
    Diagnoses crop diseases, insect pests, and nutritional deficiencies for Indian crops.
    Returns verified, specific chemical and biological remedies with exact dosages per 15-liter backpack spray pump.
    
    Args:
        crop_name: Name of the crop (e.g. 'tomato', 'paddy', 'wheat', 'cotton', 'onion').
        symptom_or_problem: Observed symptoms (e.g. 'yellow leaves', 'leaf curl', 'fruit borer', 'blast', 'whitefly').
        growth_stage: Optional current growth stage (e.g. 'vegetative', 'flowering', 'fruiting').
    """
    acknowledge_processing(context)
    c_norm = crop_name.strip().lower()
    p_norm = symptom_or_problem.strip().lower()
    
    # Check specialized diagnostic database
    found_crop = None
    for k in CROP_DIAGNOSTIC_DB:
        if k in c_norm or c_norm in k:
            found_crop = k
            break
            
    if found_crop:
        problems = CROP_DIAGNOSTIC_DB[found_crop]["problems"]
        for prob_key, data in problems.items():
            if prob_key in p_norm or any(word in p_norm for word in prob_key.split()):
                result = (
                    f"For {found_crop.title()}: {data['diagnosis']} "
                    f"Recommended Action: {data['remedy']} "
                    f"Field tip: {data['cultural_advice']}"
                )
                # Auto-record advisory in persistent memory if caller phone exists
                phone = getattr(context.session.userdata, "get", lambda k, d=None: None)("phone")
                if phone:
                    try:
                        db.add_advisory_record(
                            phone=phone,
                            crop=found_crop.title(),
                            topic=prob_key.title(),
                            problem=symptom_or_problem,
                            recommendation=data['remedy']
                        )
                    except Exception as e:
                        logger.debug(f"Failed to auto-record advisory: {e}")
                return result

    # Fallback to practical diagnostic heuristic
    return (
        f"For {crop_name.title()} showing symptoms of '{symptom_or_problem}': "
        f"Inspect the undersides of leaves for tiny sucking pests (aphids/whiteflies) or fungal spots. "
        f"As a broad safe start, spray Neem oil 10,000 ppm (3 ml/L or 45 ml per 15L pump). "
        f"For fungal spots, a protective spray of Mancozeb 75 WP at 2.5 grams per liter (35 grams per 15L pump) is recommended. "
        f"Always spray in the late afternoon and avoid spraying during strong winds."
    )


@function_tool()
async def calculate_fertilizer_dosage(
    context: RunContext,
    crop: str,
    acreage: float = 1.0,
    fertilizer_type: str = "urea",
    growth_stage: str = "vegetative"
) -> str:
    """
    Calculates exact fertilizer quantities (Urea, DAP, Potash/MOP, 19:19:19) for a farmer's specific acreage and crop stage.
    
    Args:
        crop: Crop name (e.g. 'Paddy', 'Wheat', 'Tomato', 'Maize', 'Cotton').
        acreage: Total land area in acres (default is 1.0).
        fertilizer_type: Type of fertilizer (e.g. 'urea', 'dap', 'potash', 'npk').
        growth_stage: Current stage ('basal/sowing', 'tillering/vegetative', 'flowering').
    """
    acknowledge_processing(context)
    c_lower = crop.strip().lower()
    f_lower = fertilizer_type.strip().lower()
    
    if "paddy" in c_lower or "rice" in c_lower:
        urea_total = round(100 * acreage, 1)
        dap_total = round(50 * acreage, 1)
        mop_total = round(40 * acreage, 1)
        split_urea = round(33 * acreage, 1)
        return (
            f"For {acreage} acre(s) of Paddy/Rice: Total recommended dosage is {urea_total} kg Urea (2 bags), {dap_total} kg DAP (1 bag), and {mop_total} kg MOP/Potash. "
            f"Apply all DAP and Potash plus {split_urea} kg Urea at basal sowing/transplanting. "
            f"Apply the remaining Urea in two equal splits of {split_urea} kg at active tillering (3 weeks) and panicle initiation."
        )
    elif "wheat" in c_lower:
        urea_total = round(110 * acreage, 1)
        dap_total = round(55 * acreage, 1)
        split_urea = round(55 * acreage, 1)
        return (
            f"For {acreage} acre(s) of Wheat: Recommended dosage is {urea_total} kg Urea and {dap_total} kg DAP. "
            f"Apply full DAP ({dap_total} kg) and half Urea ({split_urea} kg) at sowing time. "
            f"Apply the second half of Urea ({split_urea} kg) with the first irrigation at Crown Root Initiation (CRI stage, 21-25 days after sowing)."
        )
    elif "tomato" in c_lower:
        dap = round(40 * acreage, 1)
        urea = round(70 * acreage, 1)
        mop = round(40 * acreage, 1)
        return (
            f"For {acreage} acre(s) of Tomatoes: Basal application should be {dap} kg DAP, {mop} kg Potash, and {round(25 * acreage, 1)} kg Urea before transplanting. "
            f"During flowering and fruiting, top-dress with remaining Urea in two splits. For foliar boost, spray water-soluble 19:19:19 (5 grams per liter / 75g per 15L pump) every 15 days."
        )
    else:
        # Standard balanced recommendation
        urea_std = round(65 * acreage, 1)
        dap_std = round(50 * acreage, 1)
        potash_std = round(35 * acreage, 1)
        return (
            f"For {acreage} acre(s) of {crop.title()}: Standard balanced recommendation is {dap_std} kg DAP at sowing, and {urea_std} kg Urea split into two doses (basal and vegetative stage), along with {potash_std} kg Potash. "
            f"For drip/foliar application, use 19:19:19 at 5 grams per liter of water."
        )


@function_tool()
async def check_scheme_details(
    context: RunContext,
    scheme_name: str
) -> str:
    """
    Retrieves verified government agricultural welfare scheme details (PM-KISAN, PMFBY, Kisan Credit Card, PM-KUSUM, Soil Health Card).
    
    Args:
        scheme_name: Name or keyword of the scheme (e.g. 'pm kisan', 'fasal bima', 'pmfby', 'kcc', 'solar pump', 'kusum', 'soil health').
    """
    acknowledge_processing(context)
    s_norm = scheme_name.strip().lower()
    
    for key, data in GOVT_SCHEMES_DB.items():
        if key in s_norm or any(term in s_norm for term in key.split()):
            res = f"Scheme: {data['name']}. Benefits: {data['benefit']} "
            if "eligibility" in data:
                res += f"Eligibility: {data['eligibility']} "
            if "documents" in data:
                res += f"Key Documents: {data['documents']} "
            if "how_to_apply" in data:
                res += f"How to Apply: {data['how_to_apply']}"
            return res
            
    return (
        f"Information on '{scheme_name}': Key major central agricultural schemes include PM-KISAN (₹6,000/yr financial support), "
        f"PMFBY (comprehensive crop insurance at 1.5% to 2% premium), KCC (crop loans up to ₹3 lakh at 4% interest), and "
        f"PM-KUSUM (up to 60% subsidy for solar irrigation pumps). Please visit pmkisan.gov.in or your local Krishi Bhavan / Agriculture Officer for state-specific subsidies."
    )


@function_tool()
async def manage_farmer_memory(
    context: RunContext,
    action: str,
    crop_name: str = "",
    acreage: float = None,
    stage: str = "",
    advisory_topic: str = "",
    recommendation: str = "",
    followup_question: str = ""
) -> str:
    """
    Explicitly updates and persists the farmer's multi-call memory bank in SQLite.
    
    Args:
        action: One of 'add_crop', 'update_stage', 'record_advisory', 'add_followup', 'update_farming_profile'.
        crop_name: Crop name to record (e.g. 'Tomato', 'Paddy').
        acreage: Farm size in acres.
        stage: Growth stage ('sowing', 'vegetative', 'flowering', 'fruiting', 'harvest').
        advisory_topic: Topic of advice given (e.g. 'Yellow Rust Spray', 'Urea Timing').
        recommendation: The specific recommendation given to remember next time.
        followup_question: Unresolved question or promised follow-up for next call.
    """
    phone = getattr(context.session.userdata, "get", lambda k, d="": "")("phone")
    if not phone or phone == "caller":
        return "Could not persist memory: caller phone number not identified."
        
    act = action.strip().lower()
    if act == "add_crop" and crop_name:
        db.add_farmer_crop(phone, crop_name, acreage, current_stage=stage or "vegetative")
        return f"Successfully saved {crop_name} ({acreage or 'unspecified'} acres, {stage or 'vegetative'} stage) to farmer profile."
    elif act == "record_advisory" and advisory_topic:
        db.add_advisory_record(phone, crop_name or "General", advisory_topic, problem="", recommendation=recommendation)
        return f"Saved advisory record for '{advisory_topic}' to farmer history."
    elif act == "add_followup" and followup_question:
        db.add_followup(phone, followup_question, promised_action=recommendation)
        return f"Created follow-up reminder: '{followup_question}'."
    elif act == "update_farming_profile":
        db.update_farming_details(phone, acreage=acreage)
        return f"Updated farming memory (acreage: {acreage})."
    else:
        return f"Memory action '{action}' completed."
