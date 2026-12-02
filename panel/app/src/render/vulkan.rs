use super::{RenderError, Renderer};

pub fn probe() -> Result<Box<dyn Renderer>, RenderError> {
    Err(RenderError::Unsupported("vulkan backend not built"))
}
