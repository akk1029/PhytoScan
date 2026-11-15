"""
rice_layers.py
═══════════════════════════════════════════════════════════════════════
Custom Keras layers that are baked INTO saved models.

Kept in its own tiny module (no heavy imports beyond TensorFlow) because
both sides need it: the training scripts build with it, and
models/model_loader.py must import it so Keras can deserialize a saved
model that contains it.
"""

import tensorflow as tf
from tensorflow.keras import layers


@tf.keras.utils.register_keras_serializable(package="phytoscan")
class BackbonePreprocess(layers.Layer):
    """
    Convert [0,1] RGB float input into the range a given ImageNet backbone
    was actually pre-trained on.

    Why this is necessary for a fair comparison
    ───────────────────────────────────────────
    rice_common.build_generators() rescales every image to [0,1], and the
    VGG16 model was trained that way. But each pretrained backbone has its
    own canonical input normalisation:

        'tf'    (MobileNetV2)  expects [-1, 1]
        'caffe' (ResNet50)     expects BGR channel order, mean-subtracted,
                               on a 0-255 scale
        'raw'                  passthrough, for a from-scratch model

    Feeding a backbone the wrong input range means its pretrained filters
    see a distribution they were never trained on, which costs accuracy for
    a reason that has nothing to do with the architecture. Since the point
    of the benchmark is to compare architectures, handicapping the
    challengers that way would quietly bias the result toward VGG16.

    Doing this INSIDE the model (rather than in the data pipeline) keeps
    the shared pipeline identical for every model and makes each saved
    model self-contained: it always normalises its own input, so the app's
    inference path needs no per-model special casing and cannot mismatch.
    """

    # Channel means used by the original Caffe-trained weights, in RGB order.
    CAFFE_MEAN_RGB = (123.68, 116.779, 103.939)

    def __init__(self, mode: str = "raw", **kwargs):
        super().__init__(**kwargs)
        if mode not in ("raw", "tf", "caffe"):
            raise ValueError(f"mode must be raw|tf|caffe, got {mode!r}")
        self.mode = mode

    def call(self, inputs):
        x = tf.cast(inputs, self.compute_dtype)

        if self.mode == "raw":
            return x

        # Undo the pipeline's 1/255 rescale, back to the 0-255 scale that
        # both canonical preprocessors are defined against.
        x = x * tf.constant(255.0, dtype=x.dtype)

        if self.mode == "tf":
            # MobileNetV2: scale to [-1, 1]
            return x / tf.constant(127.5, dtype=x.dtype) - tf.constant(1.0, dtype=x.dtype)

        # 'caffe' (ResNet50): RGB -> BGR, then subtract the per-channel mean.
        # The channel reversal matters: these weights were trained on BGR,
        # and conv1 stays frozen during fine-tuning, so it never adapts.
        x = tf.reverse(x, axis=[-1])
        mean_bgr = tf.constant(self.CAFFE_MEAN_RGB[::-1], dtype=x.dtype)
        return x - mean_bgr

    def compute_output_shape(self, input_shape):
        return input_shape

    def get_config(self):
        config = super().get_config()
        config.update({"mode": self.mode})
        return config


# Which normalisation each architecture's pretrained weights expect.
PREPROCESS_MODE = {
    "simple_cnn":  "raw",     # trained from scratch on [0,1]
    "mobilenetv2": "tf",
    "resnet50":    "caffe",
    "vgg16":       "caffe",   # for reference only; the shipped VGG16 model
                              # was trained on [0,1] and is NOT rebuilt here
}
