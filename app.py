import os
import cv2
import numpy as np
from PIL import Image
import tensorflow as tf
import gradio as gradio

# Path to your uploaded cloud weights file
MODEL_PATH = "lumina_cxr_precision.h5"

if os.path.exists(MODEL_PATH):
    print("🎯 Loading production weights into Lumina CXR Engine...")
    model = tf.keras.models.load_model(MODEL_PATH)
else:
    print(f"⚠️ {MODEL_PATH} not found in this folder. Please drag and drop it here.")

# STRICT LAYER MATCHING: The model you trained handles these 2 target classes
CLASSES = ['Normal', 'Pneumonia']

def preprocess_xray(pil_image):
    img_array = np.array(pil_image)
    
    # Force 3-channel RGB matching what MobileNetV2 trained on
    if len(img_array.shape) == 2:
        img_array = cv2.cvtColor(img_array, cv2.COLOR_GRAY2RGB)
    elif img_array.shape == 4:
        img_array = cv2.cvtColor(img_array, cv2.COLOR_RGBA2RGB)
        
    resized_img = cv2.resize(img_array, (224, 224))
    normalized_img = resized_img.astype('float32') / 255.0
    final_input = np.expand_dims(normalized_img, axis=0)
    return final_input

def predict_disease(input_image):
    if input_image is None:
        return "Please upload a valid chest X-Ray image."
        
    processed_data = preprocess_xray(input_image)
    predictions = model.predict(processed_data)[0] # Grab the first batch prediction array
    
    # Direct mapping to real probability scores
    results = {CLASSES[i]: float(predictions[i]) for i in range(len(CLASSES))}
    return results

desc = """
### Production Pulmonary Diagnostic Screening Support Tool
*Utilizing a Transfer-Learned MobileNetV2 deep neural backbone trained directly on the NIH Chest X-ray dataset.*
"""

interface = gradio.Interface(
    fn=predict_disease,
    inputs=gradio.Image(type="pil", label="Upload Chest X-Ray (DICOM/PNG/JPG)"),
    outputs=gradio.Label(num_top_classes=2, label="Diagnostic Probability Breakdown"),
    title="Lumina CXR — Deep Learning Pulmonary Classification",
    description=desc,
    theme="soft",
    flagging_mode="never"
)

if __name__ == "__main__":
    interface.launch(share=True)
