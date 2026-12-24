# EnviroScan — Drone-Based Street Litter Detection

EnviroScan is a computer-vision project for detecting and counting litter in top-down aerial imagery. It investigates synthetic-data training and evaluates detectors on real UAVVaste imagery.

 
**Team:** Abdelrahman Ibrahim Farouk; Eyad Hany

## Project overview

Real litter cut-outs from UAVVaste were combined with clean aerial backgrounds from VisDrone to prepare synthetic training imagery. Models were evaluated on real UAVVaste Fold A images, with clean-background tests used to measure false detections.

The project work includes dataset preparation and annotation conversion, synthetic dataset preparation, YOLO26n R2 reference results, RF-DETR Nano V1 training and evaluation, Fold A evaluation, object-size recall, clean-background false alarms, and qualitative error analysis.

## Experimental status

| Component | Status |
|---|---|
| Dataset preparation and validation | Completed |
| YOLO26n R2 baseline | Existing reference results |
| RF-DETR Nano V1, 50 epochs | Completed |
| Real Fold A evaluation | Completed |
| Model comparison and error analysis | Completed |


Synthetic validation metrics must not be confused with real-image test performance.

## Key reported results

### RF-DETR Nano V1 — real Fold A
- Images: 107
- Ground-truth boxes: 528
- mAP50: 0.74418
- mAP50–95: 0.3275
- Precision: 0.77871
- Recall: 0.70644
- F1: 0.74081
- Count error: -9.28%
- Best F1 confidence threshold: 0.20

### YOLO26n R2 — results
- mAP50: 0.772
- Precision: 0.836
- Recall: 0.686
- F1: 0.750
- Count error: -18%
- Best F1 confidence threshold: 0.32


## Repository layout

```text
.
├── README.md
├── .gitignore
├── notebooks/
├── configs/
├── report/
```

## Setup

Create a virtual environment:

```bash
python -m venv .venv
```

Windows PowerShell:
```powershell
.venv\Scripts\activate
```

Linux / macOS:
```bash
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

The RF-DETR V1 training environment used `rfdetr==1.13.2`. Record the actual Python, PyTorch, CUDA, and other package versions from the final notebooks before claiming exact reproducibility.

## Data and model files

Large datasets and checkpoints are intentionally excluded:
- Do not commit UAVVaste or VisDrone source datasets.
- Do not commit generated full-size image datasets.
- Do not commit `.pt`, `.pth`, `.onnx`, or TensorRT engine files.
- Add data access instructions only after checking dataset licences and sharing permissions.

## Reproducibility

For each experiment, document the notebook/script, dataset split, annotation format, model configuration, training arguments, runtime versions, evaluation method, confidence threshold, and permitted data/checkpoint access instructions.

## report

Place the final technical report in `report/`. Keep raw datasets, temporary predictions, caches, and large checkpoints outside Git.

## Permissions and licence

Public visibility does not grant permission to redistribute third-party datasets, images, model weights, or code. Check each source's terms before adding or mirroring those materials.

No open-source licence is included in this starter package. Until the project owners choose and add a licence, standard copyright restrictions apply.
